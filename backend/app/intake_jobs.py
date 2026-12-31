"""Durable, row-by-row CSV extraction for local document intake."""

import hashlib
import logging
from pathlib import PurePosixPath
from threading import Semaphore, Thread

from fastapi import HTTPException
from psycopg.types.json import Jsonb

from app.db import connect
from app.folder_intake import (EXTRACTION_INSTRUCTION, ExtractedCase, dataset_slug,
                               apply_csv_columns, csv_column_roles, fill_subject_gaps,
                               read_units, safe_path, verified_fields)

log = logging.getLogger(__name__)
_model_slot = Semaphore(1)


def _status(row):
    return {'id': row[0], 'dataset_slug': row[1], 'path': row[2], 'status': row[3],
            'total_rows': row[4], 'completed_rows': row[5], 'error': row[6],
            'file_id': row[7], 'content_sha256': row[8], 'unreviewed_cases': row[9]}


def job_status(job_id):
    with connect() as conn:
        row = conn.execute('''
            SELECT j.id, f.dataset_slug, f.relative_path, j.status,
                   j.total_units, j.completed_units, j.error, f.id, f.content_sha256,
                   (SELECT count(*) FROM source_cases c WHERE c.ingested_file_id = f.id
                    AND c.triage_status = 'unreviewed')
            FROM intake_jobs j JOIN ingested_files f ON f.id = j.ingested_file_id
            WHERE j.id = %s
        ''', (job_id,)).fetchone()
    if not row:
        raise HTTPException(404, 'CSV import job not found')
    return _status(row)


def recent_jobs():
    with connect() as conn:
        rows = conn.execute('''
            SELECT j.id, f.dataset_slug, f.relative_path, j.status,
                   j.total_units, j.completed_units, j.error, f.id, f.content_sha256,
                   (SELECT count(*) FROM source_cases c WHERE c.ingested_file_id = f.id
                    AND c.triage_status = 'unreviewed')
            FROM intake_jobs j JOIN ingested_files f ON f.id = j.ingested_file_id
            ORDER BY j.created_at DESC LIMIT 10
        ''').fetchall()
    return [_status(row) for row in rows]


def enqueue_csv(*, collection, relative_path, data, ollama,
                replace_file_id=None, expected_hash=None):
    path = safe_path(relative_path)
    if PurePosixPath(path).suffix.lower() != '.csv':
        raise HTTPException(422, 'This endpoint accepts CSV files only')
    text, units = read_units(path, data)
    slug = dataset_slug(collection)
    digest = hashlib.sha256(data).hexdigest()
    file_id = hashlib.sha256((slug + '\0' + path).encode()).hexdigest()[:32]
    if replace_file_id and replace_file_id != file_id:
        raise HTTPException(409, 'Replacement does not match the selected uploaded file')
    job_id = hashlib.sha256((file_id + '\0' + digest).encode()).hexdigest()[:32]
    with connect() as conn, conn.transaction():
        conn.execute('''
            INSERT INTO datasets (slug, name, data_type, license_note)
            VALUES (%s, %s, 'company_document', 'Locally uploaded documents; access controlled by local deployment')
            ON CONFLICT (slug) DO NOTHING
        ''', (slug, collection.strip()))
        previous = conn.execute('SELECT content_sha256 FROM ingested_files WHERE id = %s FOR UPDATE',
                                (file_id,)).fetchone()
        if expected_hash and (not previous or previous[0] != expected_hash):
            raise HTTPException(409, 'This file changed since you opened it. Reload before editing.')
        if replace_file_id and not previous:
            raise HTTPException(404, 'Uploaded file not found')
        if previous and previous[0] != digest:
            if not replace_file_id:
                raise HTTPException(409, 'A different file already uses this collection and path. Replace it from Uploaded files or choose a new path.')
            from app.file_store import purge_cases, require_idle_files
            require_idle_files(conn, [file_id])
            purge_cases(conn, [file_id])
            conn.execute('DELETE FROM intake_jobs WHERE ingested_file_id = %s', (file_id,))
            conn.execute('''
                UPDATE ingested_files SET content_sha256 = %s, text_content = %s,
                    imported_at = now() WHERE id = %s
            ''', (digest, text, file_id))
        if not previous:
            conn.execute('''
                INSERT INTO ingested_files (id, dataset_slug, relative_path,
                    content_sha256, file_type, text_content)
                VALUES (%s, %s, %s, %s, '.csv', %s)
            ''', (file_id, slug, path, digest, text))
        existing = conn.execute('SELECT status FROM intake_jobs WHERE id = %s FOR UPDATE',
                                (job_id,)).fetchone()
        if existing and existing[0] == 'failed':
            conn.execute('''
                UPDATE intake_jobs SET status = 'queued', error = NULL, updated_at = now()
                WHERE id = %s
            ''', (job_id,))
        elif not existing:
            if previous:
                count, unreviewed = conn.execute('''
                    SELECT count(*), count(*) FILTER (WHERE triage_status = 'unreviewed')
                    FROM source_cases WHERE ingested_file_id = %s
                ''', (file_id,)).fetchone()
                if count:
                    return {'id': None, 'dataset_slug': slug, 'path': path, 'status': 'complete',
                            'total_rows': count, 'completed_rows': count, 'error': None,
                            'file_id': file_id, 'content_sha256': digest,
                            'unreviewed_cases': unreviewed}
            conn.execute('''
                INSERT INTO intake_jobs (id, ingested_file_id, content_sha256, total_units)
                VALUES (%s, %s, %s, %s)
            ''', (job_id, file_id, digest, len(units)))
    start_worker(job_id, ollama)
    return job_status(job_id)


def start_worker(job_id, ollama):
    Thread(target=_run, args=(job_id, ollama), daemon=True,
           name=f'csv-intake-{job_id[:8]}').start()


def resume_jobs(ollama):
    with connect() as conn:
        ids = [row[0] for row in conn.execute('''
            SELECT id FROM intake_jobs WHERE status IN ('queued', 'running')
        ''').fetchall()]
    for job_id in ids:
        start_worker(job_id, ollama)


def _run(job_id, ollama):
    try:
        with connect() as conn:
            # Session lock prevents two server workers from processing the same job.
            locked = conn.execute('SELECT pg_try_advisory_lock(hashtextextended(%s, 0))',
                                  (job_id,)).fetchone()[0]
            if not locked:
                return
            try:
                with _model_slot:
                    _process(conn, job_id, ollama)
            finally:
                conn.execute('SELECT pg_advisory_unlock(hashtextextended(%s, 0))', (job_id,))
    except Exception:
        log.exception('CSV intake job %s stopped unexpectedly', job_id)
        try:
            with connect() as conn:
                conn.execute('''
                    UPDATE intake_jobs SET status = 'failed',
                        error = 'Import stopped unexpectedly. Upload the same file to retry.',
                        updated_at = now()
                    WHERE id = %s AND status IN ('queued', 'running')
                ''', (job_id,))
        except Exception:
            log.exception('Could not record failure for CSV intake job %s', job_id)


def _process(conn, job_id, ollama):
    row = conn.execute('''
        SELECT j.ingested_file_id, f.dataset_slug, f.relative_path, f.text_content,
               j.completed_units, j.status
        FROM intake_jobs j JOIN ingested_files f ON f.id = j.ingested_file_id
        WHERE j.id = %s
    ''', (job_id,)).fetchone()
    if not row or row[5] not in ('queued', 'running'):
        return
    file_id, slug, path, text_content, completed, _ = row
    _, units = read_units(path, text_content.encode('utf-8'))
    roles = csv_column_roles(units[0][0], ollama)
    conn.execute("UPDATE intake_jobs SET status = 'running', updated_at = now() WHERE id = %s", (job_id,))
    for unit_index in range(completed + 1, len(units) + 1):
        unit, _ = units[unit_index - 1]
        try:
            case = ollama.structured(ExtractedCase, EXTRACTION_INSTRUCTION,
                                     'SOURCE TEXT:\n' + unit, num_predict=2048)
            fields = fill_subject_gaps(verified_fields(case, unit), unit, ollama)
            fields = apply_csv_columns(fields, unit, roles)
            fields['source_location'] = {'path': path, 'section': unit_index, 'case': 1}
            if not fields['reported_problem']:
                fields['extraction_warning'] = 'The model did not provide a supported reported problem. Review the original text.'
            case_id = f'folder-{file_id}-{unit_index:03d}-01'
            with conn.transaction():
                conn.execute('''
                    INSERT INTO source_cases (id, dataset_slug, source_record_id, raw_text,
                        extracted_fields, ingested_file_id)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    ON CONFLICT (id) DO NOTHING
                ''', (case_id, slug, case_id, unit, Jsonb(fields), file_id))
                conn.execute('''
                    UPDATE intake_jobs SET completed_units = %s, updated_at = now() WHERE id = %s
                ''', (unit_index, job_id))
        except Exception as exc:
            log.exception('CSV intake row %s failed in job %s', unit_index, job_id)
            conn.execute('''
                UPDATE intake_jobs SET status = 'failed', error = %s, updated_at = now()
                WHERE id = %s
            ''', (f'Row {unit_index} failed: {str(exc)[:300]}', job_id))
            return
    conn.execute("UPDATE intake_jobs SET status = 'complete', updated_at = now() WHERE id = %s", (job_id,))

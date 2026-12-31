"""Manage uploaded collections and all knowledge derived from their files."""

from fastapi import HTTPException

from app.db import connect


def collections():
    with connect() as conn:
        rows = conn.execute('''
            SELECT d.slug, d.name, f.id, f.relative_path, f.file_type,
                   f.content_sha256, f.imported_at,
                   (SELECT count(*) FROM source_cases c WHERE c.ingested_file_id = f.id),
                   (SELECT count(*) FROM knowledge_records k JOIN source_cases c
                    ON c.id = k.source_case_id WHERE c.ingested_file_id = f.id),
                   (SELECT count(*) FROM source_cases c WHERE c.ingested_file_id = f.id
                    AND c.triage_status = 'unreviewed'),
                   (SELECT j.status FROM intake_jobs j WHERE j.ingested_file_id = f.id
                    ORDER BY j.created_at DESC LIMIT 1)
            FROM datasets d JOIN ingested_files f ON f.dataset_slug = d.slug
            WHERE d.data_type = 'company_document'
            ORDER BY d.name, f.relative_path
        ''').fetchall()
    result = {}
    for slug, name, file_id, path, file_type, digest, imported_at, cases, records, unreviewed, import_status in rows:
        item = result.setdefault(slug, {'slug': slug, 'name': name, 'files': []})
        item['files'].append({
            'id': file_id, 'path': path, 'file_type': file_type,
            'content_sha256': digest,
            'imported_at': imported_at.isoformat(), 'cases': cases,
            'linked_records': records, 'unreviewed_cases': unreviewed,
            'import_status': import_status,
        })
    return list(result.values())


def file_detail(file_id):
    with connect() as conn:
        row = conn.execute('''
            SELECT f.id, f.dataset_slug, f.relative_path, f.file_type,
                   f.content_sha256, f.text_content
            FROM ingested_files f JOIN datasets d ON d.slug = f.dataset_slug
            WHERE f.id = %s AND d.data_type = 'company_document'
        ''', (file_id,)).fetchone()
    if not row:
        raise HTTPException(404, 'Uploaded file not found')
    return {'id': row[0], 'dataset_slug': row[1], 'path': row[2],
            'file_type': row[3], 'content_sha256': row[4],
            'text_content': row[5] if row[3] != '.pdf' else None}


def bulk_triage_file(file_id, request):
    note = request.note.strip()
    if not note:
        raise HTTPException(422, 'Explain how this file was verified')
    with connect() as conn, conn.transaction():
        from app.source_cases import resolve_reviewer
        reviewer, expert_id = resolve_reviewer(conn, request.reviewer_expert_id, request.reviewer)
        file = conn.execute('''
            SELECT f.content_sha256, f.relative_path
            FROM ingested_files f JOIN datasets d ON d.slug = f.dataset_slug
            WHERE f.id = %s AND d.data_type = 'company_document' FOR UPDATE OF f
        ''', (file_id,)).fetchone()
        if not file:
            raise HTTPException(404, 'Uploaded file not found')
        if file[0] != request.expected_hash:
            raise HTTPException(409, 'This file changed since you opened it. Reload before bulk triage.')
        unfinished = conn.execute('''
            SELECT 1 FROM intake_jobs WHERE ingested_file_id = %s
              AND status <> 'complete' LIMIT 1
        ''', (file_id,)).fetchone()
        if unfinished:
            raise HTTPException(409, 'Finish or retry CSV extraction before bulk triage')
        total = conn.execute('SELECT count(*) FROM source_cases WHERE ingested_file_id = %s',
                             (file_id,)).fetchone()[0]
        if total == 0:
            raise HTTPException(409, 'This file has no extracted cases to triage')
        changed = conn.execute('''
            WITH updated AS (
                UPDATE source_cases SET triage_status = 'reviewed', triaged_by = %s,
                    triaged_expert_id = %s, triaged_at = now(), triage_note = %s
                WHERE ingested_file_id = %s AND triage_status = 'unreviewed'
                RETURNING id
            )
            INSERT INTO source_case_triage_events
                (source_case_id, previous_status, next_status, reviewer, note, reviewer_expert_id)
            SELECT id, 'unreviewed', 'reviewed', %s, %s, %s FROM updated
            RETURNING id
        ''', (reviewer, expert_id, note, file_id, reviewer, note, expert_id)).fetchall()
    return {'path': file[1], 'total_cases': total, 'triaged': len(changed),
            'unchanged': total - len(changed)}


def require_collection(conn, slug):
    row = conn.execute('SELECT name FROM datasets WHERE slug = %s AND data_type = %s FOR UPDATE',
                       (slug, 'company_document')).fetchone()
    if not row:
        raise HTTPException(404, 'Uploaded collection not found')
    return row[0]


def purge_cases(conn, file_ids):
    """Delete linked gaps and approved records before their source cases."""
    if not file_ids:
        return {'cases': 0, 'records': 0, 'gaps': 0}
    case_ids = [row[0] for row in conn.execute('''
        SELECT id FROM source_cases WHERE ingested_file_id = ANY(%s::text[]) FOR UPDATE
    ''', (file_ids,)).fetchall()]
    record_ids = [row[0] for row in conn.execute('''
        SELECT id FROM knowledge_records WHERE source_case_id = ANY(%s::text[]) FOR UPDATE
    ''', (case_ids,)).fetchall()]
    gaps = conn.execute('''
        DELETE FROM gaps WHERE source_case_id = ANY(%s::text[])
           OR linked_knowledge_id = ANY(%s::text[])
    ''', (case_ids, record_ids)).rowcount
    conn.execute('DELETE FROM knowledge_corrections WHERE knowledge_record_id = ANY(%s::text[])',
                 (record_ids,))
    conn.execute('DELETE FROM review_events WHERE knowledge_record_id = ANY(%s::text[])',
                 (record_ids,))
    conn.execute('DELETE FROM knowledge_records WHERE id = ANY(%s::text[])', (record_ids,))
    conn.execute('DELETE FROM source_case_field_events WHERE source_case_id = ANY(%s::text[])',
                 (case_ids,))
    conn.execute('DELETE FROM source_cases WHERE id = ANY(%s::text[])', (case_ids,))
    return {'cases': len(case_ids), 'records': len(record_ids), 'gaps': gaps}


def require_idle_files(conn, file_ids):
    busy = conn.execute('''
        SELECT 1 FROM intake_jobs WHERE ingested_file_id = ANY(%s::text[])
          AND status IN ('queued', 'running') LIMIT 1
    ''', (file_ids,)).fetchone()
    if busy:
        raise HTTPException(409, 'CSV extraction is in progress. Wait for it to finish before changing or deleting this file.')


def delete_files(slug, file_ids):
    with connect() as conn, conn.transaction():
        require_collection(conn, slug)
        rows = conn.execute('''
            SELECT id FROM ingested_files WHERE dataset_slug = %s AND id = ANY(%s::text[])
            FOR UPDATE
        ''', (slug, file_ids)).fetchall()
        if len(rows) != len(file_ids) or not rows:
            raise HTTPException(404, 'Uploaded file not found')
        ids = [row[0] for row in rows]
        require_idle_files(conn, ids)
        counts = purge_cases(conn, ids)
        conn.execute('DELETE FROM ingested_files WHERE id = ANY(%s::text[])', (ids,))
        if not conn.execute('SELECT 1 FROM ingested_files WHERE dataset_slug = %s LIMIT 1',
                            (slug,)).fetchone():
            conn.execute('DELETE FROM datasets WHERE slug = %s', (slug,))
    return {'files': len(ids), **counts}


def delete_file(file_id):
    with connect() as conn:
        row = conn.execute('''
            SELECT f.dataset_slug FROM ingested_files f JOIN datasets d ON d.slug = f.dataset_slug
            WHERE f.id = %s AND d.data_type = 'company_document'
        ''', (file_id,)).fetchone()
    if not row:
        raise HTTPException(404, 'Uploaded file not found')
    return delete_files(row[0], [file_id])


def delete_folder(slug, path):
    from app.folder_intake import safe_path
    path = safe_path(path)
    with connect() as conn:
        rows = conn.execute('''
            SELECT id FROM ingested_files WHERE dataset_slug = %s
              AND left(relative_path, length(%s)) = %s
            ORDER BY id
        ''', (slug, path + '/', path + '/')).fetchall()
    if not rows:
        raise HTTPException(404, 'Uploaded folder not found')
    return delete_files(slug, [row[0] for row in rows])


def delete_collection(slug):
    with connect() as conn, conn.transaction():
        require_collection(conn, slug)
        ids = [row[0] for row in conn.execute('''
            SELECT id FROM ingested_files WHERE dataset_slug = %s FOR UPDATE
        ''', (slug,)).fetchall()]
        require_idle_files(conn, ids)
        counts = purge_cases(conn, ids)
        conn.execute('DELETE FROM ingested_files WHERE dataset_slug = %s', (slug,))
        conn.execute('DELETE FROM datasets WHERE slug = %s', (slug,))
    return {'files': len(ids), **counts}


def replace_file(file_id, data, ollama, expected_hash=None):
    from app.folder_intake import ingest_file
    with connect() as conn:
        row = conn.execute('''
            SELECT d.name, f.relative_path, f.content_sha256
            FROM ingested_files f JOIN datasets d ON d.slug = f.dataset_slug
            WHERE f.id = %s AND d.data_type = 'company_document'
        ''', (file_id,)).fetchone()
    if not row:
        raise HTTPException(404, 'Uploaded file not found')
    with connect() as conn:
        require_idle_files(conn, [file_id])
    return ingest_file(collection=row[0], relative_path=row[1], data=data, ollama=ollama,
                       replace_file_id=file_id, expected_hash=expected_hash)

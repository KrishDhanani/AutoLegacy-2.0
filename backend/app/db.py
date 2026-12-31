"""Small, explicit database commands for the 2.0 storage migration."""

import argparse
import hashlib
import json
import os
import re
from pathlib import Path

import psycopg
from dotenv import load_dotenv
from psycopg.types.json import Jsonb

ROOT = Path(__file__).resolve().parents[1]
MIGRATIONS = ROOT / 'db' / 'migrations'


def connect():
    load_dotenv(ROOT / '.env')
    url = os.getenv('DATABASE_URL', 'postgresql:///autolegacy')
    return psycopg.connect(url, autocommit=True)


def migrate(conn):
    conn.execute('''
        CREATE TABLE IF NOT EXISTS schema_migrations (
            name TEXT PRIMARY KEY,
            sha256 TEXT NOT NULL,
            applied_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
    ''')
    applied = dict(conn.execute('SELECT name, sha256 FROM schema_migrations'))
    for path in sorted(MIGRATIONS.glob('*.sql')):
        sql = path.read_text()
        digest = hashlib.sha256(sql.encode()).hexdigest()
        if path.name in applied:
            if applied[path.name] != digest:
                raise RuntimeError(f'{path.name} changed after it was applied; create a new migration')
            print(f'Already applied: {path.name}')
            continue
        with conn.transaction():
            conn.execute(sql)
            conn.execute(
                'INSERT INTO schema_migrations (name, sha256) VALUES (%s, %s)',
                (path.name, digest),
            )
        print(f'Applied: {path.name}')


def import_demo(conn):
    """Copy the committed synthetic 1.0 fixtures; safe to run more than once."""
    experts = json.loads((ROOT / 'data' / 'experts.json').read_text())
    records = json.loads((ROOT / 'data' / 'knowledge_base.json').read_text())
    with conn.transaction():
        for expert in experts:
            conn.execute('''
                INSERT INTO experts (id, name, specialty, experience_years, bio, synthetic, photo)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (id) DO NOTHING
            ''', (
                expert['id'], expert['name'], expert['specialty'],
                expert['experience_years'], expert['bio'], expert['synthetic'],
                expert.get('photo'),
            ))
        for record in records:
            if record.get('source_type') != 'synthetic':
                raise ValueError(f"Demo record {record['id']} is not marked synthetic")
            conn.execute('''
                INSERT INTO knowledge_records (
                    id, expert_id, problem, content, original_transcript,
                    provenance_kind, review_status
                ) VALUES (%s, %s, %s, %s, %s, 'synthetic', 'approved')
                ON CONFLICT (id) DO NOTHING
            ''', (
                record['id'], record.get('expert_id'), record['problem'],
                Jsonb(record), record.get('original_transcript'),
            ))
    print(f'Demo import complete: {len(experts)} experts, {len(records)} knowledge records in fixture')


def parse_f150_samples(text):
    """Return complete variation blocks, rejecting partial blocks."""
    start = re.compile(r'^VARIATION (\d+) of \d+$')
    end = re.compile(r'^END OF VARIATION (\d+)$')
    samples = []
    current_id = None
    lines = []
    for line in text.splitlines():
        opening = start.fullmatch(line.strip())
        closing = end.fullmatch(line.strip())
        if opening:
            if current_id is not None:
                raise ValueError(f'Variation {current_id} has no end marker')
            current_id = int(opening.group(1))
            lines = [line]
        elif closing:
            if current_id != int(closing.group(1)):
                raise ValueError(f'Unexpected end marker for variation {closing.group(1)}')
            lines.append(line)
            samples.append((current_id, '\n'.join(lines)))
            current_id = None
            lines = []
        elif current_id is not None:
            lines.append(line)
    if current_id is not None:
        raise ValueError(f'Variation {current_id} has no end marker')
    if not samples:
        raise ValueError('No complete variations found')
    return samples


def import_f150(conn, path):
    from app.source_import import common_case

    samples = parse_f150_samples(path.read_text())
    slug = 'f150-repair-samples'
    source_url = 'https://huggingface.co/datasets/CJJones/F150_Truck_Repair_LLM_Synthetic_Training_Data_Sample'
    inserted = 0
    with conn.transaction():
        conn.execute('''
            INSERT INTO datasets (slug, name, source_url, data_type, license_note)
            VALUES (%s, %s, %s, 'synthetic_dialogue', %s)
            ON CONFLICT (slug) DO UPDATE
            SET source_url = COALESCE(datasets.source_url, EXCLUDED.source_url)
        ''', (slug, 'F-150 Vehicle Repair Samples', source_url,
              'User-provided local sample; reuse rights not recorded'))
        for position, (number, body) in enumerate(samples, start=1):
            record_id = f'f150-sample-{position:04d}'
            fields = common_case(kind='vehicle', make='Ford', model='F-150')
            fields.update({'block': position, 'variation': number})
            existing = conn.execute(
                'SELECT raw_text, extracted_fields FROM source_cases WHERE id = %s', (record_id,)
            ).fetchone()
            if existing:
                if existing[0] != body:
                    raise ValueError(f'{record_id} already exists with different text')
                if existing[1] == {'block': position, 'variation': number}:
                    conn.execute('UPDATE source_cases SET extracted_fields = %s WHERE id = %s',
                                 (Jsonb(fields), record_id))
                conn.execute('UPDATE source_cases SET source_url = %s WHERE id = %s AND source_url IS NULL',
                             (source_url, record_id))
                continue
            conn.execute('''
                INSERT INTO source_cases (
                    id, dataset_slug, source_record_id, source_url, raw_text, extracted_fields
                ) VALUES (%s, %s, %s, %s, %s, %s)
            ''', (record_id, slug, f'block-{position}', source_url, body, Jsonb(fields)))
            inserted += 1
    print(f'F-150 import complete: {len(samples)} unreviewed source cases ({inserted} new)')


def import_local(conn, knowledge_path, experts_path, feedback_path):
    """Import the user's local JSON state without overwriting newer DB edits."""
    from app.schemas import Expert, GapRecord, Knowledge

    baseline = {item.id: item for item in (
        Knowledge.model_validate(row) for row in json.loads(
            (ROOT / 'data' / 'knowledge_base.json').read_text()))}
    experts = [Expert.model_validate(row) for row in json.loads(experts_path.read_text())]
    records = [Knowledge.model_validate(row) for row in json.loads(knowledge_path.read_text())]
    gaps = ([GapRecord.model_validate(row) for row in json.loads(feedback_path.read_text())]
            if feedback_path.exists() else [])
    if len({item.id for item in records}) != len(records):
        raise ValueError('Local knowledge has duplicate IDs')
    if len({item.id for item in gaps}) != len(gaps):
        raise ValueError('Local gaps have duplicate IDs')
    added_records = updated_records = added_gaps = 0
    with conn.transaction():
        for expert in experts:
            conn.execute('''
                INSERT INTO experts (id, name, specialty, experience_years, bio, synthetic, photo)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (id) DO NOTHING
            ''', (expert.id, expert.name, expert.specialty, expert.experience_years,
                  expert.bio, expert.synthetic, expert.photo))
        for record in records:
            if record.review_status not in {'pending', 'approved', 'rejected'}:
                raise ValueError(f'Cannot import unsaved draft {record.id}')
            existing = conn.execute('SELECT content FROM knowledge_records WHERE id = %s',
                                    (record.id,)).fetchone()
            if existing:
                old = Knowledge.model_validate(existing[0])
                if old == record:
                    continue
                if record.id not in baseline or old != baseline[record.id]:
                    raise ValueError(f'{record.id} differs from the local file and bundled baseline; import stopped')
                conn.execute('''
                    UPDATE knowledge_records
                    SET expert_id = %s, problem = %s, content = %s, original_transcript = %s,
                        review_status = %s, reviewed_by = %s, reviewed_at = %s
                    WHERE id = %s
                ''', (record.expert_id, record.problem, Jsonb(record.model_dump(mode='json')),
                      record.original_transcript, record.review_status, record.reviewed_by,
                      record.reviewed_at, record.id))
                conn.execute('DELETE FROM knowledge_passages WHERE knowledge_record_id = %s',
                             (record.id,))
                updated_records += 1
            else:
                synthetic = conn.execute('SELECT synthetic FROM experts WHERE id = %s',
                                         (record.expert_id,)).fetchone() if record.expert_id else None
                conn.execute('''
                    INSERT INTO knowledge_records (
                        id, expert_id, problem, content, original_transcript,
                        provenance_kind, review_status, reviewed_by, reviewed_at
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                ''', (record.id, record.expert_id, record.problem,
                      Jsonb(record.model_dump(mode='json')), record.original_transcript,
                      'synthetic' if synthetic is None or synthetic[0] else 'real',
                      record.review_status, record.reviewed_by, record.reviewed_at))
                added_records += 1
        for gap in gaps:
            existing = conn.execute('SELECT 1 FROM gaps WHERE id = %s', (gap.id,)).fetchone()
            if existing:
                continue
            conn.execute('''
                INSERT INTO gaps (
                    id, kind, question, topic, details, email, status,
                    linked_knowledge_id, created_at, updated_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ''', (gap.id, gap.kind, gap.question, gap.topic, gap.details, gap.email,
                  gap.status, gap.linked_knowledge_id, gap.created_at, gap.created_at))
            for message in gap.messages:
                conn.execute('''
                    INSERT INTO gap_messages (gap_id, role, body, created_at)
                    VALUES (%s, %s, %s, %s)
                ''', (gap.id, message.role, message.text, message.created_at))
            added_gaps += 1
    print(f'Local import complete: {added_records} knowledge added, '
          f'{updated_records} baseline records updated, {added_gaps} gaps added')


def status(conn):
    migration_names = [row[0] for row in conn.execute(
        "SELECT name FROM schema_migrations ORDER BY name"
    )]
    print('Migrations:', ', '.join(migration_names) or 'none')
    for table in ('datasets', 'source_cases', 'experts', 'knowledge_records',
                  'knowledge_passages', 'approved_search_passages', 'gaps'):
        print(f'{table}: {conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]}')
    for label, query in (
        ('source case triage', 'SELECT triage_status, count(*) FROM source_cases GROUP BY triage_status ORDER BY triage_status'),
        ('knowledge review', 'SELECT review_status, count(*) FROM knowledge_records GROUP BY review_status ORDER BY review_status'),
    ):
        values = ', '.join(f'{name}={count}' for name, count in conn.execute(query))
        print(f'{label}: {values or "none"}')


def main():
    parser = argparse.ArgumentParser(description='AutoLegacy PostgreSQL setup')
    parser.add_argument('command', choices=('migrate', 'import-demo', 'import-f150', 'import-nhtsa',
                                            'import-maintnorm', 'import-local', 'index', 'search',
                                            'source-cases', 'source-case', 'status'))
    parser.add_argument('question', nargs='?', help='Search question or source case ID')
    parser.add_argument('--file', type=Path, help='Input file for an import command')
    parser.add_argument('--dataset-dir', type=Path, default=ROOT / 'data',
                        help='Directory containing the MaintNorm combined splits')
    parser.add_argument('--dataset', help='Filter source-cases by dataset slug')
    parser.add_argument('--limit', type=int, help='NHTSA import maximum (0 for all), or source-cases list maximum')
    parser.add_argument('--knowledge-file', type=Path, help='Local JSON knowledge file to import')
    parser.add_argument('--experts-file', type=Path, help='Local JSON experts file to import')
    parser.add_argument('--feedback-file', type=Path, help='Local JSON feedback file to import')
    args = parser.parse_args()
    try:
        with connect() as conn:
            if args.command == 'migrate':
                migrate(conn)
            elif args.command == 'import-demo':
                import_demo(conn)
            elif args.command == 'import-f150':
                import_f150(conn, args.file or ROOT / 'data' / 'F150_Vehicle_Repair_Samples.txt')
            elif args.command == 'import-nhtsa':
                from app.source_import import import_nhtsa
                import_nhtsa(conn, args.file or ROOT / 'data' / 'COMPLAINTS_RECEIVED_2025-2026.txt',
                             1000 if args.limit is None else args.limit)
            elif args.command == 'import-maintnorm':
                from app.source_import import import_maintnorm
                import_maintnorm(conn, args.dataset_dir)
            elif args.command == 'import-local':
                from app.config import load_settings
                settings = load_settings()
                local_knowledge = ROOT / 'data' / 'knowledge_base.local.json'
                import_local(conn, args.knowledge_file or (local_knowledge if local_knowledge.exists() else settings.knowledge_path),
                             args.experts_file or settings.experts_path,
                             args.feedback_file or settings.feedback_path)
            elif args.command == 'index':
                from app.db_retrieval import DatabaseRetrieval
                added, skipped = DatabaseRetrieval().index()
                print(f'Passages: {added} embedded, {skipped} already current')
            elif args.command == 'search':
                if not args.question:
                    parser.error('search requires a question')
                from app.db_retrieval import search
                sources = search(args.question)
                if sources:
                    for source in sources:
                        print(f'{source.distance:.3f} {source.id} — {source.problem}')
                else:
                    print('No matching approved case found')
            elif args.command == 'source-case':
                if not args.question:
                    parser.error('source-case requires an ID')
                from app.source_import import show_case
                show_case(conn, args.question)
            elif args.command == 'source-cases':
                limit = 10 if args.limit is None else args.limit
                if limit < 1 or limit > 100:
                    parser.error('source-cases --limit must be between 1 and 100')
                rows = conn.execute('''
                    SELECT id, dataset_slug, source_record_id, triage_status,
                           extracted_fields->>'reported_problem'
                    FROM source_cases
                    WHERE (%s::text IS NULL OR dataset_slug = %s)
                    ORDER BY dataset_slug, source_record_id
                    LIMIT %s
                ''', (args.dataset, args.dataset, limit)).fetchall()
                for case_id, slug, source_id, triage, problem in rows:
                    print(f'{case_id} | {slug} | {source_id} | {triage} | {(problem or "")[:100]}')
            else:
                status(conn)
    except psycopg.OperationalError as exc:
        parser.exit(1, f'Database unavailable: {exc}\n')
    except (FileNotFoundError, ValueError) as exc:
        parser.exit(1, f'Import failed: {exc}\n')


if __name__ == '__main__':
    main()

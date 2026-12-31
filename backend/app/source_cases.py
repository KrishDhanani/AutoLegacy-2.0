"""Browse and triage imported evidence without publishing it as knowledge."""

from fastapi import HTTPException
from psycopg.types.json import Jsonb

from app.db import connect
from app.schemas import (SourceCaseDataset, SourceCaseDetail, SourceCaseLinkedKnowledge,
                         SourceCaseListItem, SourceCasePage, SourceCaseSummary,
                         SourceCaseTriage, SourceCaseFieldCorrection)


def resolve_reviewer(conn, expert_id, fallback_name):
    if expert_id:
        row = conn.execute('SELECT name FROM experts WHERE id = %s', (expert_id,)).fetchone()
        if not row:
            raise HTTPException(422, 'Select an expert from the interview expert list')
        return row[0], expert_id
    name = fallback_name.strip()
    if not name:
        raise HTTPException(422, 'Select an expert')
    return name, None


def summary():
    with connect() as conn:
        rows = conn.execute('''
            SELECT d.slug, d.name, d.data_type, c.triage_status, count(c.id)
            FROM datasets d
            LEFT JOIN source_cases c ON c.dataset_slug = d.slug
            GROUP BY d.slug, d.name, d.data_type, c.triage_status
            ORDER BY d.slug, c.triage_status
        ''').fetchall()
    statuses = {name: 0 for name in ('unreviewed', 'needs_review', 'reviewed', 'rejected')}
    datasets = {}
    for slug, name, data_type, status, count in rows:
        item = datasets.setdefault(slug, SourceCaseDataset(
            slug=slug, name=name, data_type=data_type, total=0))
        item.total += count
        if status:
            statuses[status] += count
    return SourceCaseSummary(total=sum(statuses.values()), statuses=statuses,
                             datasets=list(datasets.values()))


def list_cases(*, dataset=None, status=None, q='', limit=20, offset=0):
    query = '''
        FROM source_cases c JOIN datasets d ON d.slug = c.dataset_slug
        WHERE (%s::text IS NULL OR c.dataset_slug = %s)
          AND (%s::text IS NULL OR c.triage_status = %s)
          AND (
            %s = '' OR position(lower(%s) in lower(
              c.source_record_id || ' ' || COALESCE(c.extracted_fields->>'reported_problem', '') || ' ' ||
              COALESCE(c.extracted_fields->'subject'->>'make', '') || ' ' ||
              COALESCE(c.extracted_fields->'subject'->>'model', '')
            )) > 0
          )
    '''
    params = (dataset, dataset, status, status, q, q)
    with connect() as conn:
        total = conn.execute('SELECT count(*) ' + query, params).fetchone()[0]
        rows = conn.execute('''
            SELECT c.id, c.dataset_slug, c.source_record_id, d.data_type,
                   c.triage_status, left(c.extracted_fields->>'reported_problem', 180),
                   c.extracted_fields->'subject'->>'make',
                   c.extracted_fields->'subject'->>'model'
        ''' + query + 'ORDER BY c.imported_at, c.id LIMIT %s OFFSET %s',
                            (*params, limit, offset)).fetchall()
    return SourceCasePage(total=total, limit=limit, offset=offset,
                          items=[SourceCaseListItem(
                              id=row[0], dataset_slug=row[1], source_record_id=row[2],
                              data_type=row[3], triage_status=row[4],
                              reported_problem=row[5], vehicle_make=row[6],
                              vehicle_model=row[7],
                          ) for row in rows])


def detail(case_id):
    with connect() as conn:
        row = conn.execute('''
            SELECT c.id, c.dataset_slug, c.source_record_id, d.data_type,
                   c.triage_status, c.source_url, c.raw_text, c.extracted_fields,
                   c.triaged_by, c.triaged_at, c.triage_note, c.triaged_expert_id
            FROM source_cases c JOIN datasets d ON d.slug = c.dataset_slug
            WHERE c.id = %s
        ''', (case_id,)).fetchone()
        if not row:
            raise HTTPException(404, 'Source case not found')
        linked = conn.execute('''
            SELECT id, problem, review_status FROM knowledge_records
            WHERE source_case_id = %s ORDER BY created_at, id
        ''', (case_id,)).fetchall()
    fields = row[7]
    subject = fields.get('subject') or {}
    return SourceCaseDetail(
        id=row[0], dataset_slug=row[1], source_record_id=row[2],
        data_type=row[3], triage_status=row[4], source_url=row[5],
        raw_text=row[6], fields=fields, triaged_by=row[8],
        triaged_at=row[9].isoformat() if row[9] else None,
        triage_note=row[10], triaged_expert_id=row[11], reported_problem=fields.get('reported_problem'),
        vehicle_make=subject.get('make'), vehicle_model=subject.get('model'),
        linked_knowledge=[SourceCaseLinkedKnowledge(
            id=item[0], problem=item[1], review_status=item[2]) for item in linked],
    )


def triage(case_id: str, request: SourceCaseTriage):
    note = request.note.strip()
    if request.status in {'needs_review', 'rejected'} and not note:
        raise HTTPException(422, 'Add a reason for this triage decision')
    with connect() as conn:
        with conn.transaction():
            reviewer, expert_id = resolve_reviewer(conn, request.reviewer_expert_id, request.reviewer)
            previous = conn.execute('''
                SELECT triage_status, triaged_by, triage_note, triaged_expert_id
                FROM source_cases WHERE id = %s FOR UPDATE
            ''', (case_id,)).fetchone()
            if not previous:
                raise HTTPException(404, 'Source case not found')
            if previous == (request.status, reviewer, note, expert_id):
                return detail(case_id)
            conn.execute('''
                UPDATE source_cases SET triage_status = %s, triaged_by = %s,
                    triaged_expert_id = %s, triaged_at = now(), triage_note = %s
                WHERE id = %s
            ''', (request.status, reviewer, expert_id, note, case_id))
            conn.execute('''
                INSERT INTO source_case_triage_events (
                    source_case_id, previous_status, next_status, reviewer, note, reviewer_expert_id
                ) VALUES (%s, %s, %s, %s, %s, %s)
            ''', (case_id, previous[0], request.status, reviewer, note, expert_id))
    return detail(case_id)


def correct_field(case_id: str, request: SourceCaseFieldCorrection):
    from app.folder_intake import QuotedValue, _supported
    name = request.field_name
    value = request.value.strip() if request.value else None
    if value and not request.quote.strip():
        raise HTTPException(422, 'Select or paste an exact supporting quote from the source')
    array_fields = {'operating_conditions', 'tests_performed', 'observed_results'}
    if request.append and name not in array_fields:
        raise HTTPException(422, 'Append is only available for list fields')
    with connect() as conn, conn.transaction():
        reviewer, expert_id = resolve_reviewer(conn, request.reviewer_expert_id, request.reviewer)
        row = conn.execute('''
            SELECT raw_text, extracted_fields FROM source_cases WHERE id = %s FOR UPDATE
        ''', (case_id,)).fetchone()
        if not row:
            raise HTTPException(404, 'Source case not found')
        quote = _supported(QuotedValue(value=value, quote=request.quote), row[0]) if value else None
        if value and quote is None:
            raise HTTPException(422, 'The supporting quote was not found in the original source text')
        fields = row[1]
        key = name.removeprefix('vehicle_') if name.startswith('vehicle_') else name
        target = fields.setdefault('subject', {}) if name.startswith('vehicle_') else fields
        previous = target.get(key)
        evidence = fields.setdefault('field_evidence', {})
        if name in array_fields:
            target[key] = ([*target.get(key, []), value] if request.append and value else [value] if value else [])
            evidence[name] = ([*evidence.get(name, []), quote.quote] if request.append and quote
                              else [quote.quote] if quote else [])
        else:
            target[key] = value
            evidence[name] = [quote.quote] if quote else []
        missing = [field for field in ('reported_problem', 'operating_conditions', 'tests_performed',
                                     'observed_results', 'confirmed_cause', 'repair') if not fields.get(field)]
        if not fields['subject'].get('make') and not fields['subject'].get('model'):
            missing.insert(0, 'vehicle_or_equipment')
        fields['missing_fields'] = missing
        fields['format_version'] = max(2, fields.get('format_version', 1))
        conn.execute('UPDATE source_cases SET extracted_fields = %s WHERE id = %s',
                     (Jsonb(fields), case_id))
        conn.execute('''
            INSERT INTO source_case_field_events
                (source_case_id, reviewer, reviewer_expert_id, field_name, previous_value, next_value, supporting_quote)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
        ''', (case_id, reviewer, expert_id, name, Jsonb(previous), Jsonb(target[key]), quote.quote if quote else None))
    return detail(case_id)

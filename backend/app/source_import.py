"""Import unreviewed external cases with one source-faithful shape."""

import json
import re
from pathlib import Path

from psycopg.types.json import Jsonb


CASE_FIELDS = ('reported_problem', 'operating_conditions', 'tests_performed',
               'observed_results', 'confirmed_cause', 'repair')


def common_case(*, kind, reported_problem=None, make=None, model=None, year=None,
                component=None, normalized_text=None):
    """Record only explicit source details; unknowns stay empty."""
    fields = {
        'format_version': 1,
        'subject': {'kind': kind, 'make': make, 'model': model, 'year': year},
        'component': component,
        'reported_problem': reported_problem,
        'operating_conditions': [],
        'tests_performed': [],
        'observed_results': [],
        'confirmed_cause': None,
        'repair': None,
    }
    if normalized_text is not None:
        fields['normalized_text'] = normalized_text
    fields['missing_fields'] = [name for name in CASE_FIELDS if not fields[name]]
    if not make and not model:
        fields['missing_fields'].insert(0, 'vehicle_or_equipment')
    return fields


def parse_nhtsa_row(line, line_number):
    """Read the 51-column NHTSA flat format without retaining identity columns."""
    columns = line.rstrip('\r\n').split('\t')
    if len(columns) != 51:
        raise ValueError(f'NHTSA line {line_number}: expected 51 columns, got {len(columns)}')
    if columns[45].strip() != 'V':
        return None  # The first import covers vehicles, not tires or child seats.
    complaint_id = columns[0].strip()
    description = columns[19].strip()
    if not complaint_id or not description:
        return None
    make, model, year = (columns[index].strip() or None for index in (3, 4, 5))
    if year == '9999':
        year = None
    fields = common_case(kind='vehicle', reported_problem=description,
                         make=make, model=model, year=year,
                         component=columns[11].strip() or None)
    fields['odi_number'] = columns[1].strip() or None
    fields['received_date'] = columns[16].strip() or None
    return (f'nhtsa-{complaint_id}', complaint_id, description, fields,
            f'https://api.nhtsa.gov/complaints/odinumber?odinumber={columns[1].strip()}')


def nhtsa_cases(path, limit=1000):
    if limit < 0:
        raise ValueError('NHTSA limit must be zero or positive')
    count = 0
    with path.open(encoding='utf-8') as stream:
        for line_number, line in enumerate(stream, start=1):
            item = parse_nhtsa_row(line, line_number)
            if item is None:
                continue
            yield item
            count += 1
            if limit and count >= limit:
                break


def maintnorm_cases(path, split):
    """Keep the token annotations verbatim and expose original/normalized text."""
    if split not in {'train', 'val', 'test'}:
        raise ValueError(f'Unsupported MaintNorm split: {split}')
    block = []
    index = 0

    def convert(lines, number):
        pairs = []
        for line in lines:
            columns = line.split('\t')
            if len(columns) != 2 or not columns[0]:
                raise ValueError(f'MaintNorm {split} record {number}: expected token and normalization column')
            pairs.append(columns)
        original = ' '.join(left for left, _ in pairs)
        normalized = ' '.join(right for _, right in pairs if right)
        fields = common_case(kind='equipment', reported_problem=original,
                             normalized_text=normalized)
        source_id = f'{split}-{number:05d}'
        return (f'maintnorm-{source_id}', source_id, '\n'.join(lines), fields,
                f'https://huggingface.co/datasets/nlp-tlp/MaintNorm/blob/main/{split}_combined.norm')

    with path.open(encoding='utf-8') as stream:
        for line in stream:
            line = line.rstrip('\r\n')
            if not line:
                if block:
                    index += 1
                    yield convert(block, index)
                    block = []
            else:
                block.append(line)
    if block:
        index += 1
        yield convert(block, index)


def import_cases(conn, *, slug, name, data_type, source_url, license_note, cases):
    """Insert a source batch atomically; reruns verify existing source text."""
    inserted = existing_count = 0
    with conn.transaction():
        conn.execute('''
            INSERT INTO datasets (slug, name, source_url, data_type, license_note)
            VALUES (%s, %s, %s, %s, %s)
            ON CONFLICT (slug) DO NOTHING
        ''', (slug, name, source_url, data_type, license_note))
        for case_id, source_id, raw_text, fields, case_url in cases:
            previous = conn.execute('''
                SELECT raw_text, extracted_fields FROM source_cases
                WHERE id = %s
            ''', (case_id,)).fetchone()
            if previous:
                if previous[0] != raw_text or previous[1] != fields:
                    raise ValueError(f'{case_id} changed since import; review before replacing it')
                existing_count += 1
                continue
            conn.execute('''
                INSERT INTO source_cases (
                    id, dataset_slug, source_record_id, source_url, raw_text,
                    extracted_fields
                ) VALUES (%s, %s, %s, %s, %s, %s)
            ''', (case_id, slug, source_id, case_url, raw_text, Jsonb(fields)))
            inserted += 1
    print(f'{name}: {inserted} new unreviewed cases, {existing_count} already imported')


def import_nhtsa(conn, path: Path, limit=1000):
    match = re.fullmatch(r'COMPLAINTS_RECEIVED_(\d{4})-(\d{4})\.txt', path.name)
    if not match:
        raise ValueError('NHTSA input must be a COMPLAINTS_RECEIVED_YYYY-YYYY.txt file')
    first_year, last_year = match.groups()
    import_cases(
        conn, slug=f'nhtsa-complaints-{first_year}-{last_year}',
        name=f'NHTSA complaints received {first_year}–{last_year}',
        data_type='owner_complaint',
        source_url='https://www.nhtsa.gov/nhtsa-datasets-and-apis',
        license_note='NHTSA public complaint data; reports are not verified repairs',
        cases=nhtsa_cases(path, limit),
    )


def import_maintnorm(conn, directory: Path):
    files = [(split, directory / f'{split}_combined.norm') for split in ('train', 'val', 'test')]
    for _, path in files:
        if not path.is_file():
            raise FileNotFoundError(path)
    for split, path in files:
        import_cases(
            conn, slug=f'maintnorm-{split}', name=f'MaintNorm {split}',
            data_type='technician_note',
            source_url='https://huggingface.co/datasets/nlp-tlp/MaintNorm',
            license_note='MIT; mining maintenance notes, not automotive repair evidence',
            cases=maintnorm_cases(path, split),
        )


def show_case(conn, case_id):
    row = conn.execute('''
        SELECT dataset_slug, source_record_id, source_url, raw_text,
               extracted_fields, triage_status
        FROM source_cases WHERE id = %s
    ''', (case_id,)).fetchone()
    if not row:
        raise ValueError(f'No source case {case_id}')
    print(json.dumps({
        'id': case_id, 'dataset': row[0], 'source_record_id': row[1],
        'source_url': row[2], 'raw_text': row[3], 'fields': row[4],
        'triage_status': row[5],
    }, indent=2, ensure_ascii=False))

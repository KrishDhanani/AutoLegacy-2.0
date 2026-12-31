import pytest

from app.db import parse_f150_samples
from app.source_import import common_case, maintnorm_cases, parse_nhtsa_row


def test_f150_parser_accepts_repeated_variation_numbers_in_separate_groups():
    text = '\n'.join([
        'VARIATION 1 of 10000', 'Input: first', 'END OF VARIATION 1',
        'VARIATION 1 of 10000', 'Input: second', 'END OF VARIATION 1',
    ])
    assert parse_f150_samples(text) == [
        (1, 'VARIATION 1 of 10000\nInput: first\nEND OF VARIATION 1'),
        (1, 'VARIATION 1 of 10000\nInput: second\nEND OF VARIATION 1'),
    ]


def test_f150_parser_rejects_partial_variation():
    with pytest.raises(ValueError, match='no end marker'):
        parse_f150_samples('VARIATION 2 of 10000\nInput: incomplete')


def test_nhtsa_parser_keeps_reported_evidence_without_identity_columns():
    columns = [''] * 51
    columns[0] = '2052311'
    columns[1] = '12345678'
    columns[3:6] = ['FORD', 'FOCUS', '2014']
    columns[11] = 'ENGINE'
    columns[14] = 'VIN12345678'
    columns[16] = '20251231'
    columns[19] = 'Engine stalled at a red light.'
    columns[45] = 'V'
    columns[50] = 'Private operator'
    case_id, source_id, raw, fields, url = parse_nhtsa_row('\t'.join(columns), 1)
    assert (case_id, source_id) == ('nhtsa-2052311', '2052311')
    assert fields['subject'] == {'kind': 'vehicle', 'make': 'FORD', 'model': 'FOCUS', 'year': '2014'}
    assert fields['reported_problem'] == raw == 'Engine stalled at a red light.'
    assert fields['confirmed_cause'] is None and fields['repair'] is None
    assert 'VIN12345678' not in str(fields) + raw
    assert 'Private operator' not in str(fields) + raw
    assert url.endswith('12345678')


def test_maintnorm_parser_preserves_annotations_and_missing_fields(tmp_path):
    path = tmp_path / 'train_combined.norm'
    path.write_text('REPL\treplace\nFAN\tfan\n\nFAULT\tfault\n89\t\n', encoding='utf-8')
    cases = list(maintnorm_cases(path, 'train'))
    assert [case[0] for case in cases] == ['maintnorm-train-00001', 'maintnorm-train-00002']
    assert cases[0][2] == 'REPL\treplace\nFAN\tfan'
    assert cases[0][3]['reported_problem'] == 'REPL FAN'
    assert cases[0][3]['normalized_text'] == 'replace fan'
    assert cases[0][3]['repair'] is None
    assert 'confirmed_cause' in cases[0][3]['missing_fields']


def test_common_case_does_not_infer_a_repair_from_source_type():
    fields = common_case(kind='vehicle', make='Ford', model='F-150')
    assert fields['reported_problem'] is None
    assert fields['tests_performed'] == []
    assert fields['repair'] is None

import io
import json

import pytest
from fastapi import HTTPException

from app.folder_intake import (CsvColumnRoles, ExtractedCase, QuotedValue, SubjectEvidence,
                               apply_csv_columns, csv_column_roles, fill_subject_gaps,
                               read_units, safe_path, verified_fields)


def q(value, quote):
    return QuotedValue(value=value, quote=quote)


def test_extracts_reported_diagnosis_without_inventing_test_or_repair():
    source = ('The 2020 GMC Terrain burns oil. The mechanic diagnosed piston damage '
              'and said the engine requires replacement. No repair has been completed.')
    case = ExtractedCase(
        make=q('GMC', 'GMC'), model=q('Terrain', 'Terrain'), year=q('2020', '2020'),
        reported_problem=q('Severe oil use', 'burns oil'),
        confirmed_cause=q('Piston damage', 'mechanic diagnosed piston damage'),
        recommended_repair=q('Replace engine', 'engine requires replacement'),
        repair=q('Engine replaced', 'a repair that is not in the source'),
    )
    fields = verified_fields(case, source)
    assert fields['reported_problem'] == 'Severe oil use'
    assert fields['reported_diagnosis'] == 'Piston damage'
    assert fields['confirmed_cause'] is None
    assert fields['recommended_repair'] == 'Replace engine'
    assert fields['repair'] is None
    assert fields['field_evidence']['reported_diagnosis'] == ['mechanic diagnosed piston damage']
    assert 'repair' in fields['missing_fields']


def test_csv_and_json_rows_become_individual_units():
    _, csv_units = read_units('nested/work.csv', b'problem,component\nOil use,engine\nNo heat,heater\n')
    assert len(csv_units) == 2
    assert json.loads(csv_units[0][0])['problem'] == 'Oil use'
    _, json_units = read_units('nested/work.json', b'{"records":[{"problem":"Oil use"},{"problem":"No heat"}]}')
    assert len(json_units) == 2


def test_csv_accepts_1000_rows_but_rejects_1001():
    rows = 'problem\n' + ''.join(f'Problem {index}\n' for index in range(1000))
    _, units = read_units('work.csv', rows.encode())
    assert len(units) == 1000
    with pytest.raises(HTTPException, match='1000-section limit'):
        read_units('work.csv', (rows + 'One more\n').encode())


def test_csv_header_mapping_keeps_explicit_problem_and_full_make():
    unit = json.dumps({'COMMON PROBLEM': 'Brake noise', 'VEHICLE COMPANY': 'Maruti Suzuki',
                       'SOLUTION USED': 'Brake pad replacement'})

    class FakeModel:
        def structured(self, schema, instruction, payload, num_predict):
            assert schema is CsvColumnRoles
            return CsvColumnRoles(reported_problem='COMMON PROBLEM', make='VEHICLE COMPANY',
                                  repair='SOLUTION USED')

    roles = csv_column_roles(unit, FakeModel())
    fields = verified_fields(ExtractedCase(
        reported_problem=q('Noise', 'Brake noise'),
        make=q('Maruti', 'Maruti'), model=q('Suzuki', 'Suzuki')),
        unit)
    fields = apply_csv_columns(fields, unit, roles)
    assert fields['reported_problem'] == 'Brake noise'
    assert fields['subject']['make'] == 'Maruti Suzuki'
    assert fields['subject']['model'] is None
    assert fields['repair'] == 'Brake pad replacement'
    assert fields['field_evidence']['repair'] == ['Brake pad replacement']


def test_text_units_have_no_page_number():
    _, units = read_units('notes.txt', b'One incident')
    assert units == [('One incident', None)]


def test_missing_subject_fields_use_only_source_supported_fallback():
    source = 'The engine in my 2020 GMC Terrain consumes oil.'
    fields = verified_fields(ExtractedCase(reported_problem=q('Oil use', 'consumes oil')), source)

    class FakeModel:
        def structured(self, schema, instruction, payload, num_predict):
            assert schema is SubjectEvidence
            return SubjectEvidence(subject_quote='2020 GMC Terrain', make='GMC',
                                   model='Terrain', year='2020', component_quote='engine')

    filled = fill_subject_gaps(fields, source, FakeModel())
    assert filled['subject']['make'] == 'GMC'
    assert filled['subject']['model'] == 'Terrain'
    assert filled['subject']['year'] == '2020'
    assert filled['component'] == 'engine'
    assert filled['field_evidence']['make'] == ['2020 GMC Terrain']


def test_unsafe_path_and_unsupported_file_are_rejected():
    with pytest.raises(HTTPException):
        safe_path('../private.txt')
    with pytest.raises(HTTPException):
        read_units('photo.png', b'not an image')


def test_scanned_pdf_is_not_silently_imported():
    from pypdf import PdfWriter
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    buffer = io.BytesIO()
    writer.write(buffer)
    with pytest.raises(HTTPException, match='need OCR'):
        read_units('scan.pdf', buffer.getvalue())


def test_pdf_sections_retain_page_numbers():
    from pypdf import PdfWriter
    from pypdf.generic import DictionaryObject, NameObject, DecodedStreamObject
    writer = PdfWriter()
    for words in ('first page', 'second page'):
        page = writer.add_blank_page(width=200, height=200)
        font = DictionaryObject({NameObject('/Type'): NameObject('/Font'),
                                 NameObject('/Subtype'): NameObject('/Type1'),
                                 NameObject('/BaseFont'): NameObject('/Helvetica')})
        page[NameObject('/Resources')] = DictionaryObject({
            NameObject('/Font'): DictionaryObject({NameObject('/F1'): writer._add_object(font)})})
        stream = DecodedStreamObject()
        stream.set_data(f'BT /F1 12 Tf 10 100 Td ({words}) Tj ET'.encode())
        page[NameObject('/Contents')] = writer._add_object(stream)
    buffer = io.BytesIO()
    writer.write(buffer)
    _, units = read_units('two-pages.pdf', buffer.getvalue())
    assert units == [('first page', 1), ('second page', 2)]

"""Run with AUTOLEGACY_TEST_DATABASE_URL=postgresql:///autolegacy."""

import json
import os
import time
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg import sql
from psycopg.conninfo import make_conninfo
from psycopg.types.json import Jsonb

from app.config import Settings
from app.db import connect, import_demo, migrate
from app.db_retrieval import PostgresRAG
from app.main import create_app
from app.rag import case_clarification
from app.schemas import ChatRequest, ClarificationTurn, ExtractedKnowledge, GroundedAnswer, Knowledge
from app.source_import import common_case, import_cases
from app.folder_intake import CsvColumnRoles, ExtractedCase, QuotedValue, SubjectEvidence


class FakeOllama:
    def __init__(self):
        self.fail_embedding = False

    def embed(self, text):
        if self.fail_embedding:
            raise RuntimeError('Embedding failed')
        return [1.0] + [0.0] * 1023

    def extract(self, transcript):
        return ExtractedKnowledge(
            problem='Tyre pressure warning after wheel change',
            vehicle_make=None, vehicle_model=None, engine_type=None,
            symptoms=['Tyre pressure warning'],
            operating_conditions=['After wheel change'], possible_causes=[],
            diagnostic_steps=[], observed_test_results=[], confirmed_cause=None,
            solution=None, expert_insight=None, common_mistakes=[], safety_precautions=[],
        )

    def answer(self, payload):
        record = json.loads(payload)['records'][0]
        record_id = record['id']
        return GroundedAnswer(answer=f"The recorded case describes {record['problem']} [{record_id}].",
                              source_ids=[record_id], insufficient_evidence=False)

    def clarify(self, payload):
        return None

    def structured(self, schema, instruction, payload, num_predict=1024):
        if schema is CsvColumnRoles:
            return CsvColumnRoles(reported_problem='note')
        if schema is SubjectEvidence:
            return SubjectEvidence(subject_quote='GMC Terrain', make='GMC', model='Terrain',
                                   year='', component_quote='engine')
        if schema is not ExtractedCase:
            raise AssertionError('Unexpected structured extraction')
        return ExtractedCase(
            make=QuotedValue(value='GMC', quote='GMC'),
            model=QuotedValue(value='Terrain', quote='Terrain'),
            reported_problem=QuotedValue(value='Consumes oil', quote='consumes oil'),
            reported_diagnosis=QuotedValue(value='Piston damage', quote='diagnosed piston damage'),
            confirmed_cause=QuotedValue(value='Piston damage', quote='diagnosed piston damage'),
            recommended_repair=QuotedValue(value='Engine replacement', quote='requires engine replacement'),
        )


@pytest.fixture
def postgres_app(monkeypatch):
    url = os.getenv('AUTOLEGACY_TEST_DATABASE_URL')
    if not url:
        pytest.skip('Set AUTOLEGACY_TEST_DATABASE_URL to run PostgreSQL integration tests')
    schema = 'autolegacy_test_' + uuid4().hex
    with psycopg.connect(url, autocommit=True) as admin:
        admin.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(schema)))
    try:
        scoped_url = make_conninfo(url, options=f'-csearch_path={schema},public')
        monkeypatch.setenv('DATABASE_URL', scoped_url)
        with connect() as conn:
            migrate(conn)
            import_demo(conn)
        settings = Settings(storage_backend='postgres', retrieval_method='dense', query_expansion='off')
        model = FakeOllama()
        engine = PostgresRAG(settings, model)
        yield create_app(settings, engine), engine, model
    finally:
        with psycopg.connect(url, autocommit=True) as admin:
            admin.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(schema)))


def test_postgres_interview_review_search_and_gap_flow(postgres_app):
    app, engine, _ = postgres_app
    transcript = 'A tyre pressure warning appeared after a wheel change.'
    with TestClient(app) as client:
        assert client.get('/api/health').json()['storage_backend'] == 'postgres'
        draft = client.post('/api/interview/extract', json={
            'expert_id': 'expert-01', 'transcript': transcript,
        })
        assert draft.status_code == 200 and draft.json()['review_status'] == 'draft'
        assert client.get('/api/knowledge/pending').json() == []

        gap = client.post('/api/feedback', json={
            'question': 'Why is the warning on?', 'topic': 'Tyre warning',
            'details': 'Missing case after wheel change',
        })
        assert gap.status_code == 201
        gap_id = gap.json()['id']
        question = client.post(f'/api/feedback/{gap_id}/actions', json={
            'action': 'ask_clarification', 'text': 'Did the warning appear after the wheel change?',
        })
        assert question.json()['status'] == 'awaiting_clarification'
        reply = client.post(f'/api/feedback/{gap_id}/actions', json={
            'action': 'reply', 'text': 'Yes, immediately after.',
        })
        assert reply.json()['status'] == 'open'

        saved = client.post('/api/knowledge', json={
            'expert_id': 'expert-01', 'transcript': transcript,
            'knowledge': {
                'problem': 'Tyre pressure warning after wheel change',
                'vehicle_make': None, 'vehicle_model': None, 'engine_type': None,
                'symptoms': ['Tyre pressure warning'],
                'operating_conditions': ['After wheel change'],
                'possible_causes': [], 'diagnostic_steps': [],
                'confirmed_cause': None, 'solution': None, 'expert_insight': None,
                'common_mistakes': [], 'safety_precautions': [],
            },
        })
        assert saved.status_code == 201, saved.text
        record_id = saved.json()['id']
        assert [item['id'] for item in client.get('/api/knowledge/pending').json()] == [record_id]
        assert client.get('/api/knowledge/' + record_id).status_code == 404
        assert client.post(f'/api/feedback/{gap_id}/actions', json={
            'action': 'resolve', 'linked_knowledge_id': record_id,
        }).status_code == 422

        approved = client.post(f'/api/knowledge/{record_id}/review', json={
            'decision': 'approved', 'reviewer': 'Local reviewer',
        })
        assert approved.status_code == 200, approved.text
        assert client.get('/api/knowledge/' + record_id).status_code == 200
        assert [item.id for item in engine.retrieve(ChatRequest(
            question='What caused the tyre pressure warning after wheel change?'))] == [record_id]
        assert client.post('/api/chat', json={
            'question': 'What caused the tyre pressure warning after wheel change?',
        }).json()['sources'][0]['id'] == record_id

        resolved = client.post(f'/api/feedback/{gap_id}/actions', json={
            'action': 'resolve', 'linked_knowledge_id': record_id,
        })
        assert resolved.status_code == 200, resolved.text
        assert resolved.json()['status'] == 'resolved'
        assert [message['role'] for message in resolved.json()['messages']] == ['expert', 'reporter']
        assert client.post(f'/api/feedback/{gap_id}/actions', json={
            'action': 'reply', 'text': 'Too late',
        }).status_code == 409


def test_folder_upload_extracts_unreviewed_evidence_and_skips_unchanged(postgres_app):
    app, _, _ = postgres_app
    narrative = ('The 2020 GMC Terrain consumes oil. A mechanic diagnosed piston damage '
                 'and said it requires engine replacement.')
    with TestClient(app) as client:
        def upload(text=narrative):
            return client.post('/api/intake/file',
                data={'collection': 'Workshop archive', 'relative_path': 'reports/terrain.txt'},
                files={'file': ('terrain.txt', text.encode(), 'text/plain')})
        first = upload()
        assert first.status_code == 200, first.text
        outcome = first.json()
        assert outcome['status'] == 'imported' and outcome['cases'] == 1
        case = client.get('/api/source-cases/' + outcome['case_ids'][0]).json()
        assert case['triage_status'] == 'unreviewed'
        assert case['fields']['reported_problem'] == 'Consumes oil'
        assert case['fields']['reported_diagnosis'] == 'Piston damage'
        assert case['fields']['confirmed_cause'] is None
        assert case['fields']['repair'] is None
        assert case['fields']['recommended_repair'] == 'Engine replacement'
        assert upload().json()['status'] == 'unchanged'
        assert client.get('/api/source-cases', params={'dataset': outcome['dataset_slug']}).json()['total'] == 1
        assert upload(narrative + ' More text.').json()['status'] == 'imported'
        assert client.get('/api/source-cases', params={'dataset': outcome['dataset_slug']}).json()['total'] == 1
        invalid = client.post('/api/source-cases/' + outcome['case_ids'][0] + '/fields', json={
            'field_name': 'component', 'value': 'Engine', 'quote': 'a nonexistent phrase',
            'reviewer_expert_id': 'expert-01', 'append': False,
        })
        assert invalid.status_code == 422
        corrected = client.post('/api/source-cases/' + outcome['case_ids'][0] + '/fields', json={
            'field_name': 'component', 'value': 'Engine', 'quote': 'engine replacement',
            'reviewer_expert_id': 'expert-01', 'append': False,
        })
        assert corrected.status_code == 200 and corrected.json()['fields']['component'] == 'Engine'
        with connect() as conn:
            assert conn.execute('SELECT count(*) FROM source_case_field_events').fetchone()[0] == 1
            assert conn.execute('SELECT reviewer_expert_id FROM source_case_field_events').fetchone()[0] == 'expert-01'
        assert upload(narrative + ' Changed again.').status_code == 409
        client.post('/api/source-cases/' + outcome['case_ids'][0] + '/triage',
                    json={'status': 'reviewed', 'reviewer_expert_id': 'expert-01', 'note': ''})
        assert client.get('/api/knowledge/pending').json() == []


def test_bulk_file_triage_records_each_decision_without_approving_knowledge(postgres_app):
    app, _, _ = postgres_app
    narrative = ('The 2020 GMC Terrain consumes oil. A mechanic diagnosed piston damage '
                 'and said it requires engine replacement.')
    with TestClient(app) as client:
        imported = client.post('/api/intake/file', data={
            'collection': 'Verified workshop archive', 'relative_path': 'reports/terrain.txt',
        }, files={'file': ('terrain.txt', narrative.encode(), 'text/plain')}).json()
        file_id = imported['file_id']
        expert = client.get('/api/experts').json()[0]
        payload = {'reviewer_expert_id': expert['id'], 'note': 'Checked against signed work order',
                   'expected_hash': imported['content_sha256'], 'verified': True}
        assert client.post(f'/api/intake/files/{file_id}/triage', json={**payload, 'verified': False}).status_code == 422
        assert client.post(f'/api/intake/files/{file_id}/triage', json={**payload, 'reviewer_expert_id': 'missing'}).status_code == 422
        assert client.post(f'/api/intake/files/{file_id}/triage', json={**payload, 'expected_hash': '0' * 64}).status_code == 409
        first = client.post(f'/api/intake/files/{file_id}/triage', json=payload)
        assert first.status_code == 200, first.text
        assert first.json()['triaged'] == 1 and first.json()['unchanged'] == 0
        case = client.get('/api/source-cases/' + imported['case_ids'][0]).json()
        assert case['triage_status'] == 'reviewed' and case['triaged_by'] == expert['name']
        assert case['triaged_expert_id'] == expert['id']
        assert client.post(f'/api/intake/files/{file_id}/triage', json=payload).json()['triaged'] == 0
        with connect() as conn:
            assert conn.execute('''
                SELECT count(*) FROM source_case_triage_events WHERE source_case_id = %s
            ''', (imported['case_ids'][0],)).fetchone()[0] == 1
            assert conn.execute('''
                SELECT reviewer_expert_id FROM source_case_triage_events WHERE source_case_id = %s
            ''', (imported['case_ids'][0],)).fetchone()[0] == expert['id']
            assert conn.execute('''
                SELECT count(*) FROM knowledge_records WHERE source_case_id = %s
            ''', (imported['case_ids'][0],)).fetchone()[0] == 0


def test_csv_import_runs_in_background_and_tracks_rows(postgres_app):
    app, _, _ = postgres_app
    csv_data = ('note\n"The GMC Terrain consumes oil; a mechanic diagnosed piston damage '
                'and said it requires engine replacement."\n'
                '"The GMC Terrain consumes oil; a mechanic diagnosed piston damage '
                'and said it requires engine replacement."\n')
    with TestClient(app) as client:
        def upload():
            return client.post('/api/intake/csv-jobs', data={
                'collection': 'CSV test', 'relative_path': 'reports/vehicles.csv',
            }, files={'file': ('vehicles.csv', csv_data.encode(), 'text/csv')})
        response = upload()
        assert response.status_code == 200, response.text
        job = response.json()
        assert job['total_rows'] == 2 and job['id']
        assert any(item['id'] == job['id'] for item in client.get('/api/intake/csv-jobs').json())
        for _ in range(50):
            job = client.get('/api/intake/csv-jobs/' + job['id']).json()
            if job['status'] in {'complete', 'failed'}:
                break
            time.sleep(0.1)
        assert job['status'] == 'complete', job
        assert job['completed_rows'] == 2
        assert client.get('/api/source-cases', params={'dataset': job['dataset_slug']}).json()['total'] == 2
        assert upload().json()['status'] == 'complete'
        uploaded = client.get('/api/intake/collections').json()[0]['files'][0]
        replacement = client.put(f"/api/intake/files/{uploaded['id']}/text", json={
            'text': csv_data.splitlines()[0] + '\n' + csv_data.splitlines()[1] + '\n',
            'expected_hash': uploaded['content_sha256'],
        })
        assert replacement.status_code == 200, replacement.text
        replacement_job = replacement.json()
        for _ in range(50):
            replacement_job = client.get('/api/intake/csv-jobs/' + replacement_job['id']).json()
            if replacement_job['status'] in {'complete', 'failed'}:
                break
            time.sleep(0.1)
        assert replacement_job['status'] == 'complete', replacement_job
        assert client.get('/api/source-cases', params={'dataset': job['dataset_slug']}).json()['total'] == 1


def test_uploaded_file_edit_removes_derived_knowledge_and_folder_delete(postgres_app):
    app, engine, _ = postgres_app
    narrative = ('The 2020 GMC Terrain consumes oil. A mechanic diagnosed piston damage '
                 'and said it requires engine replacement.')
    with TestClient(app) as client:
        def upload(path):
            return client.post('/api/intake/file', data={
                'collection': 'Workshop archive', 'relative_path': path,
            }, files={'file': ('terrain.txt', narrative.encode(), 'text/plain')}).json()
        first = upload('reports/terrain.txt')
        upload('reports/second.txt')
        slug = first['dataset_slug']
        collection = client.get('/api/intake/collections').json()
        assert len(collection) == 1 and len(collection[0]['files']) == 2
        file_id = next(item['id'] for item in collection[0]['files']
                       if item['path'] == 'reports/terrain.txt')
        detail = client.get('/api/intake/files/' + file_id).json()
        case_id = first['case_ids'][0]
        record = Knowledge(id='uploaded-record', problem='Oil use', source_case_id=case_id,
                           source_type='real', review_status='approved')
        with connect() as conn, conn.transaction():
            conn.execute('''
                INSERT INTO knowledge_records
                    (id, source_case_id, problem, content, provenance_kind, review_status)
                VALUES (%s, %s, %s, %s, 'real', 'approved')
            ''', (record.id, case_id, record.problem, Jsonb(record.model_dump(mode='json'))))
            conn.execute('''
                INSERT INTO knowledge_passages
                    (knowledge_record_id, section_key, passage_text, content_hash)
                VALUES (%s, 'whole_case', 'oil use', 'hash')
            ''', (record.id,))
            conn.execute('''
                INSERT INTO gaps (id, source_case_id, topic, details, status, linked_knowledge_id)
                VALUES ('uploaded-gap', %s, 'Oil use', 'Need case', 'resolved', %s)
            ''', (case_id, record.id))
            conn.execute('''
                INSERT INTO review_events (knowledge_record_id, decision, reviewer)
                VALUES (%s, 'approved', 'Tester')
            ''', (record.id,))
        assert engine.database.related_files([record.id])[record.id]['related_file_name'] == 'terrain.txt'
        stale = client.put(f'/api/intake/files/{file_id}/text', json={
            'text': narrative + ' Updated.', 'expected_hash': '0' * 64,
        })
        assert stale.status_code == 409
        edited = client.put(f'/api/intake/files/{file_id}/text', json={
            'text': narrative + ' Updated.', 'expected_hash': detail['content_sha256'],
        })
        assert edited.status_code == 200, edited.text
        with connect() as conn:
            assert conn.execute("SELECT count(*) FROM knowledge_records WHERE id = 'uploaded-record'").fetchone()[0] == 0
            assert conn.execute("SELECT count(*) FROM gaps WHERE id = 'uploaded-gap'").fetchone()[0] == 0
            assert conn.execute("SELECT count(*) FROM knowledge_passages WHERE knowledge_record_id = 'uploaded-record'").fetchone()[0] == 0
            assert conn.execute("SELECT count(*) FROM review_events WHERE knowledge_record_id = 'uploaded-record'").fetchone()[0] == 0
        assert client.get('/api/source-cases', params={'dataset': slug}).json()['total'] == 2
        deleted = client.delete(f'/api/intake/collections/{slug}/folder', params={'path': 'reports'})
        assert deleted.status_code == 200 and deleted.json()['files'] == 2
        assert client.get('/api/intake/collections').json() == []
        assert client.get('/api/source-cases', params={'dataset': slug}).json()['total'] == 0
        upload('one.txt')
        upload('two.txt')
        files = client.get('/api/intake/collections').json()[0]['files']
        one = next(item for item in files if item['path'] == 'one.txt')
        replaced = client.post('/api/intake/files/' + one['id'] + '/replace',
            data={'expected_hash': one['content_sha256']},
            files={'file': ('one.txt', (narrative + ' Another detail.').encode(), 'text/plain')})
        assert replaced.status_code == 200 and replaced.json()['status'] == 'imported'
        assert client.delete('/api/intake/files/' + files[0]['id']).json()['files'] == 1
        assert len(client.get('/api/intake/collections').json()[0]['files']) == 1
        assert client.delete('/api/intake/collections/' + slug).json()['files'] == 1
        assert client.get('/api/intake/collections').json() == []

def test_fuzzy_semantic_recovery_requires_case_confirmation(postgres_app):
    _, engine, _ = postgres_app
    engine.database.index()
    question = 'in idol case my car over heats'
    turns = [
        ClarificationTurn(question="What is your vehicle's make and model?", answer='toyota corola'),
        ClarificationTurn(question='Did you mean "corolla" when you wrote "corola"?', answer='yes'),
    ]
    request = ChatRequest(question=question, clarifications=turns)
    assert engine.retrieve(request) == []
    candidate = engine.database.fuzzy_case(request)
    assert candidate and candidate.vehicle_make == 'Toyota'
    assert candidate.vehicle_model.startswith('Corolla')
    response = engine.ask(request)
    assert response.insufficient_evidence and response.sources == []
    assert response.clarification_question == case_clarification(candidate)
    rejected = engine.ask(ChatRequest(question=question, clarifications=[
        *turns, ClarificationTurn(question=response.clarification_question, answer='no'),
    ]))
    assert rejected.insufficient_evidence and rejected.sources == []
    assert rejected.clarification_question is None
    turns.append(ClarificationTurn(question=response.clarification_question, answer='yes'))
    confirmed = engine.ask(ChatRequest(question=question, clarifications=turns))
    assert not confirmed.insufficient_evidence
    assert [source.id for source in confirmed.sources] == [candidate.id]
    assert engine.database.fuzzy_case(ChatRequest(
        question='in idol case my Toyota over heats')) == candidate
    assert engine.database.fuzzy_case(ChatRequest(
        question='My Toyota Corolla roof leaks in rain')) is None


def test_imported_complaint_stays_unreviewed_and_out_of_search(postgres_app):
    _, engine, _ = postgres_app
    case = ('nhtsa-42', '42', 'Engine stalled at a red light.',
            common_case(kind='vehicle', make='FORD', model='FOCUS', year='2014',
                        reported_problem='Engine stalled at a red light.'),
            'https://api.nhtsa.gov/complaints/odinumber?odinumber=99')
    kwargs = dict(slug='test-nhtsa', name='Test complaints', data_type='owner_complaint',
                  source_url='https://www.nhtsa.gov/nhtsa-datasets-and-apis',
                  license_note='test', cases=[case])
    with connect() as conn:
        import_cases(conn, **kwargs)
        import_cases(conn, **kwargs)
        row = conn.execute('''
            SELECT triage_status, extracted_fields->>'confirmed_cause'
            FROM source_cases WHERE id = 'nhtsa-42'
        ''').fetchone()
        assert row == ('unreviewed', None)
        assert conn.execute("SELECT count(*) FROM knowledge_records WHERE source_case_id = 'nhtsa-42'").fetchone()[0] == 0
        assert conn.execute('SELECT count(*) FROM source_cases WHERE id = %s', ('nhtsa-42',)).fetchone()[0] == 1
    assert all(record.id != 'nhtsa-42' for record in engine.records())


def test_source_case_triage_and_linked_interview_stay_separate(postgres_app):
    app, _, _ = postgres_app
    case = ('nhtsa-99', '99', 'Engine stalled at a red light.',
            common_case(kind='vehicle', make='FORD', model='FOCUS', year='2014',
                        reported_problem='Engine stalled at a red light.'),
            'https://api.nhtsa.gov/complaints/odinumber?odinumber=99')
    with connect() as conn:
        import_cases(conn, slug='test-triage', name='Triage test', data_type='owner_complaint',
                     source_url='https://www.nhtsa.gov/nhtsa-datasets-and-apis',
                     license_note='test', cases=[case])
    with TestClient(app) as client:
        summary = client.get('/api/source-cases/summary').json()
        assert summary['total'] == 1 and summary['statuses']['unreviewed'] == 1
        page = client.get('/api/source-cases', params={'dataset': 'test-triage', 'q': 'stalled'}).json()
        assert page['total'] == 1 and page['items'][0]['id'] == 'nhtsa-99'
        assert 'raw_text' not in page['items'][0]
        assert client.get('/api/source-cases/nhtsa-99').json()['fields']['confirmed_cause'] is None
        assert client.post('/api/source-cases/nhtsa-99/triage', json={
            'status': 'needs_review', 'reviewer': 'Local reviewer', 'note': '',
        }).status_code == 422
        reviewed = client.post('/api/source-cases/nhtsa-99/triage', json={
            'status': 'needs_review', 'reviewer': 'Local reviewer',
            'note': 'Ask an expert which test confirmed the cause.',
        })
        assert reviewed.status_code == 200 and reviewed.json()['triage_status'] == 'needs_review'
        assert client.get('/api/source-cases/summary').json()['statuses']['needs_review'] == 1
        saved = client.post('/api/knowledge', json={
            'source_case_id': 'nhtsa-99', 'expert_id': 'expert-01',
            'transcript': 'Expert: I tested the fuel pump. It did not run. I replaced it.',
            'knowledge': {
                'problem': 'Engine stalled at a red light', 'vehicle_make': 'Ford',
                'vehicle_model': 'Focus', 'engine_type': None,
                'symptoms': ['Engine stalled'], 'operating_conditions': ['At a red light'],
                'possible_causes': [], 'diagnostic_steps': ['Test fuel pump'],
                'observed_test_results': ['Fuel pump did not run'],
                'confirmed_cause': 'Failed fuel pump', 'solution': 'Replaced fuel pump',
                'expert_insight': None, 'common_mistakes': [], 'safety_precautions': [],
            },
        })
        assert saved.status_code == 201, saved.text
        assert saved.json()['source_case_id'] == 'nhtsa-99'
        assert saved.json()['review_status'] == 'pending'
        assert client.get('/api/source-cases/nhtsa-99').json()['linked_knowledge'][0]['review_status'] == 'pending'
        with connect() as conn:
            assert conn.execute('''
                SELECT count(*) FROM source_case_triage_events WHERE source_case_id = 'nhtsa-99'
            ''').fetchone()[0] == 1
            assert conn.execute('''
                SELECT count(*) FROM approved_search_passages WHERE knowledge_record_id = %s
            ''', (saved.json()['id'],)).fetchone()[0] == 0


def test_failed_approval_embedding_keeps_record_pending(postgres_app):
    app, _, model = postgres_app
    with TestClient(app) as client:
        saved = client.post('/api/knowledge', json={
            'expert_id': 'expert-01', 'transcript': 'Tyre pressure warning after wheel change',
            'knowledge': {
                'problem': 'Tyre pressure warning after wheel change',
                'vehicle_make': None, 'vehicle_model': None, 'engine_type': None,
                'symptoms': ['Tyre pressure warning'], 'operating_conditions': [],
                'possible_causes': [], 'diagnostic_steps': [],
                'confirmed_cause': None, 'solution': None, 'expert_insight': None,
                'common_mistakes': [], 'safety_precautions': [],
            },
        }).json()
        model.fail_embedding = True
        with pytest.raises(RuntimeError, match='Embedding failed'):
            client.post(f"/api/knowledge/{saved['id']}/review", json={
                'decision': 'approved', 'reviewer': 'Local reviewer',
            })
        assert [record['id'] for record in client.get('/api/knowledge/pending').json()] == [saved['id']]
        with connect() as conn:
            assert conn.execute('SELECT count(*) FROM review_events WHERE knowledge_record_id = %s',
                                (saved['id'],)).fetchone()[0] == 0


def test_postgres_new_expert_and_rejected_interview_stay_out_of_search(postgres_app):
    app, _, _ = postgres_app
    with TestClient(app) as client:
        expert = client.post('/api/experts', json={
            'name': 'Alex Morgan', 'specialty': 'Electrical',
            'experience_years': 12, 'bio': 'Diagnoses electrical faults in the workshop.',
            'photo': None,
        })
        assert expert.status_code == 201
        expert_id = expert.json()['id']
        assert expert.json()['synthetic'] is False
        assert any(item['id'] == expert_id for item in client.get('/api/experts').json())
        saved = client.post('/api/knowledge', json={
            'expert_id': expert_id, 'transcript': 'Tyre pressure warning after wheel change.',
            'knowledge': {
                'problem': 'Tyre pressure warning after wheel change',
                'vehicle_make': None, 'vehicle_model': None, 'engine_type': None,
                'symptoms': ['Tyre pressure warning'], 'operating_conditions': [],
                'possible_causes': [], 'diagnostic_steps': [],
                'confirmed_cause': None, 'solution': None, 'expert_insight': None,
                'common_mistakes': [], 'safety_precautions': [],
            },
        })
        assert saved.status_code == 201, saved.text
        assert saved.json()['source_type'] == 'real'
        record_id = saved.json()['id']
        rejected = client.post(f'/api/knowledge/{record_id}/review', json={
            'decision': 'rejected', 'reviewer': 'Local reviewer',
        })
        assert rejected.status_code == 200 and rejected.json()['review_status'] == 'rejected'
        assert client.get('/api/knowledge/' + record_id).status_code == 404
        with connect() as conn:
            assert conn.execute('SELECT count(*) FROM approved_search_passages WHERE knowledge_record_id = %s',
                                (record_id,)).fetchone()[0] == 0


def test_automatic_gap_question_review_and_dashboard(postgres_app):
    app, _, _ = postgres_app
    case = ('incident-1', '1', 'The 2020 GMC Terrain stalls after warming up.',
            common_case(kind='vehicle', make='GMC', model='Terrain', year='2020',
                        component='Engine', reported_problem='Stalls after warming up'), None)
    with connect() as conn:
        import_cases(conn, slug='test-gap-flow', name='Gap workflow', data_type='owner_complaint',
                     source_url=None, license_note='test', cases=[case])
    with TestClient(app) as client:
        assert client.get('/api/gaps/dashboard').json()['eligible_cases'] == 0
        triaged = client.post('/api/source-cases/incident-1/triage', json={
            'status': 'needs_review', 'reviewer_expert_id': 'expert-01',
            'note': 'Needs diagnostic evidence.',
        })
        assert triaged.status_code == 200, triaged.text
        gaps = client.get('/api/feedback').json()
        assert len(gaps) == 1 and gaps[0]['source_case_id'] == 'incident-1'
        assert gaps[0]['origin'] == 'source_case'
        assert gaps[0]['suggested_question'] == 'What diagnostic test was performed for this problem?'
        gap_id = gaps[0]['id']
        dashboard = client.get('/api/gaps/dashboard').json()
        assert dashboard['statuses']['open'] == 1
        assert dashboard['checked_cases'] == dashboard['eligible_cases'] == 1
        assert dashboard['recurring_topics'][0] == {'topic': 'Engine', 'cases': 1}
        assert client.post('/api/gaps/scan').json()['processed'] == 0
        scan = client.post('/api/gaps/scan', params={'limit': 25, 'force': True}).json()
        assert scan['processed'] == 1 and scan['outcomes']['gap'] == 1
        assert len(client.get('/api/feedback').json()) == 1

        question = client.post(f'/api/feedback/{gap_id}/actions', json={
            'action': 'ask_clarification', 'text': gaps[0]['suggested_question'],
        })
        assert question.json()['status'] == 'awaiting_clarification'
        assert client.post(f'/api/feedback/{gap_id}/actions', json={
            'action': 'reply', 'text': 'A technician tested the fuel pump.',
        }).json()['status'] == 'open'

        saved = client.post('/api/knowledge', json={
            'source_case_id': 'incident-1', 'expert_id': 'expert-01',
            'transcript': 'The fuel pump pressure was low. I replaced the pump and verified pressure.',
            'knowledge': {
                'problem': 'Terrain stalls after warming up', 'vehicle_make': 'GMC',
                'vehicle_model': 'Terrain', 'engine_type': None,
                'symptoms': ['Stalls after warming up'], 'operating_conditions': ['Warm engine'],
                'possible_causes': [], 'diagnostic_steps': ['Tested fuel pump pressure'],
                'observed_test_results': ['Low pump pressure'],
                'confirmed_cause': 'Failed fuel pump', 'solution': 'Replaced pump and verified pressure',
                'expert_insight': None, 'common_mistakes': [], 'safety_precautions': [],
            },
        })
        assert saved.status_code == 201, saved.text
        assert client.get('/api/feedback').json()[0]['status'] == 'awaiting_review'
        assert client.post(f'/api/feedback/{gap_id}/actions', json={
            'action': 'resolve', 'linked_knowledge_id': saved.json()['id'],
        }).status_code == 422
        approved = client.post(f"/api/knowledge/{saved.json()['id']}/review", json={
            'decision': 'approved', 'reviewer': 'Local reviewer',
        })
        assert approved.status_code == 200, approved.text
        search = client.get('/api/knowledge/search', params={'q': 'Terrain stalls'})
        assert [item['id'] for item in search.json()] == [saved.json()['id']]
        linked_search = client.get('/api/knowledge/search', params={
            'q': 'Terrain stalls', 'source_case_id': 'incident-1',
        })
        assert [item['id'] for item in linked_search.json()] == [saved.json()['id']]
        assert client.get('/api/knowledge/search', params={
            'q': 'Terrain stalls', 'source_case_id': 'another-case',
        }).json() == []
        resolved = client.get('/api/feedback').json()[0]
        assert resolved['status'] == 'resolved' and resolved['linked_knowledge_id'] == saved.json()['id']
        assert client.get('/api/gaps/dashboard').json()['statuses']['resolved'] == 1


def test_unrelated_source_linked_approval_does_not_close_gap(postgres_app):
    app, _, _ = postgres_app
    case = ('incident-2', '2', 'GMC Terrain overheats in traffic.',
            common_case(kind='vehicle', make='GMC', model='Terrain',
                        reported_problem='Overheats in traffic'), None)
    with connect() as conn:
        import_cases(conn, slug='test-gap-mismatch', name='Gap mismatch', data_type='owner_complaint',
                     source_url=None, license_note='test', cases=[case])
    with TestClient(app) as client:
        client.post('/api/source-cases/incident-2/triage', json={
            'status': 'reviewed', 'reviewer_expert_id': 'expert-01', 'note': '',
        })
        gap_id = client.get('/api/feedback').json()[0]['id']
        saved = client.post('/api/knowledge', json={
            'source_case_id': 'incident-2', 'expert_id': 'expert-01',
            'transcript': 'Ford Focus tyre pressure warning. Tested the sensor and replaced it.',
            'knowledge': {
                'problem': 'Tyre pressure warning', 'vehicle_make': 'Ford',
                'vehicle_model': 'Focus', 'engine_type': None,
                'symptoms': ['Tyre pressure warning'], 'operating_conditions': [],
                'possible_causes': [], 'diagnostic_steps': ['Tested sensor'],
                'observed_test_results': ['Sensor failed'],
                'confirmed_cause': 'Failed sensor', 'solution': 'Replaced sensor',
                'expert_insight': None, 'common_mistakes': [], 'safety_precautions': [],
            },
        }).json()
        approved = client.post(f"/api/knowledge/{saved['id']}/review", json={
            'decision': 'approved', 'reviewer': 'Local reviewer',
        })
        assert approved.status_code == 200, approved.text
        assert client.get('/api/feedback').json()[0]['status'] == 'open'
        assert client.post(f'/api/feedback/{gap_id}/actions', json={
            'action': 'resolve', 'linked_knowledge_id': saved['id'],
        }).status_code == 422
        rejected_source = client.post('/api/source-cases/incident-2/triage', json={
            'status': 'rejected', 'reviewer_expert_id': 'expert-01',
            'note': 'This source describes an unrelated incident.',
        })
        assert rejected_source.status_code == 200
        assert client.get('/api/feedback').json()[0]['status'] == 'dismissed'
        assert client.get('/api/gaps/dashboard').json()['eligible_cases'] == 0


def test_batch_gap_scan_resumes_from_database_checks(postgres_app):
    app, _, _ = postgres_app
    cases = [(f'older-{number}', str(number), 'GMC Terrain has a coolant leak.',
              common_case(kind='vehicle', make='GMC', model='Terrain',
                          reported_problem='Coolant leak'), None)
             for number in range(3)]
    with connect() as conn:
        import_cases(conn, slug='test-gap-batch', name='Older triaged cases',
                     data_type='owner_complaint', source_url=None, license_note='test', cases=cases)
        conn.execute("UPDATE source_cases SET triage_status = 'reviewed' WHERE dataset_slug = 'test-gap-batch'")
    with TestClient(app) as client:
        first = client.post('/api/gaps/scan', params={'limit': 2}).json()
        assert first['processed'] == 2 and first['remaining'] == 1
        second = client.post('/api/gaps/scan', params={'limit': 2}).json()
        assert second['processed'] == 1 and second['remaining'] == 0
        assert client.post('/api/gaps/scan', params={'limit': 2}).json()['processed'] == 0
        assert client.get('/api/gaps/dashboard').json()['checked_cases'] == 3
        assert len(client.get('/api/feedback').json()) == 3

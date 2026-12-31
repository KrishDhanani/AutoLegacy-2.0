"""PostgreSQL implementation of the interview, review, expert, and gap workflow."""

from datetime import datetime, timezone
from uuid import uuid4

from fastapi import HTTPException
from psycopg.types.json import Jsonb

from app.capture import Capture, validate_expert_photo
from app.db import connect
from app.rag import matches_topic
from app.schemas import Expert, GapMessage, GapRecord, Knowledge


def supports_source_case(conn, case_id, record):
    row = conn.execute('SELECT extracted_fields FROM source_cases WHERE id = %s', (case_id,)).fetchone()
    if not row:
        return False
    fields = row[0]
    subject = fields.get('subject') or {}
    for field, value in (('make', record.vehicle_make), ('model', record.vehicle_model)):
        expected = subject.get(field)
        if expected and value and expected.casefold() != value.casefold():
            return False
    return bool(fields.get('reported_problem') and record.diagnostic_steps
                and record.observed_test_results and record.confirmed_cause and record.solution
                and matches_topic(fields['reported_problem'], record))


class PostgresCapture(Capture):
    def experts(self):
        with connect() as conn:
            rows = conn.execute('''
                SELECT id, name, specialty, experience_years, bio, synthetic, photo
                FROM experts ORDER BY created_at, id
            ''').fetchall()
        return [Expert(id=row[0], name=row[1], specialty=row[2],
                       experience_years=row[3], bio=row[4], synthetic=row[5], photo=row[6])
                for row in rows]

    def create_expert(self, request):
        validate_expert_photo(request.photo)
        expert = Expert(id=str(uuid4()), name=request.name, specialty=request.specialty,
                        experience_years=request.experience_years, bio=request.bio,
                        synthetic=False, photo=request.photo)
        with connect() as conn:
            conn.execute('''
                INSERT INTO experts (id, name, specialty, experience_years, bio, synthetic, photo)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
            ''', (expert.id, expert.name, expert.specialty, expert.experience_years,
                  expert.bio, expert.synthetic, expert.photo))
        return expert

    def save(self, request):
        expert = self.expert(request.expert_id)
        if request.knowledge.problem.strip().lower() == 'not specified':
            raise HTTPException(422, 'A meaningful automotive problem is required')
        record = Knowledge(id=str(uuid4()), expert_id=expert.id, expert_name=expert.name,
                           experience_years=expert.experience_years, original_transcript=request.transcript,
                           domain='Automotive', category=expert.specialty, review_status='pending',
                           source_case_id=request.source_case_id,
                           source_type='synthetic' if expert.synthetic else 'real',
                           **request.knowledge.model_dump())
        with connect() as conn:
            with conn.transaction():
                if request.source_case_id:
                    source = conn.execute('''
                        SELECT c.triage_status, d.data_type
                        FROM source_cases c JOIN datasets d ON d.slug = c.dataset_slug
                        WHERE c.id = %s
                    ''', (request.source_case_id,)).fetchone()
                    if not source:
                        raise HTTPException(404, 'Source case not found')
                    if source[0] not in {'needs_review', 'reviewed'}:
                        raise HTTPException(422, 'Triage the source case before linking an interview')
                    if source[1] == 'technician_note':
                        raise HTTPException(422, 'Industrial maintenance notes cannot be linked as automotive knowledge')
                conn.execute('''
                    INSERT INTO knowledge_records (
                        id, source_case_id, expert_id, problem, content, original_transcript,
                        provenance_kind, review_status
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, 'pending')
                ''', (record.id, request.source_case_id, record.expert_id, record.problem,
                      Jsonb(record.model_dump(mode='json')), record.original_transcript,
                      'synthetic' if expert.synthetic else 'real'))
                if request.source_case_id:
                    conn.execute('''
                        UPDATE gaps SET status = 'awaiting_review', updated_at = now()
                        WHERE source_case_id = %s AND origin = 'source_case'
                          AND status NOT IN ('resolved', 'dismissed')
                    ''', (request.source_case_id,))
        return record

    def pending(self):
        return [record for record in self.engine.records(include_pending=True)
                if record.review_status == 'pending']

    def review(self, record_id, request):
        with connect() as conn:
            row = conn.execute('''
                SELECT content, review_status, source_case_id FROM knowledge_records WHERE id = %s
            ''', (record_id,)).fetchone()
            if not row:
                raise HTTPException(404, 'Knowledge record not found')
            if row[1] != 'pending':
                raise HTTPException(409, 'Only pending knowledge can be reviewed')
            record = Knowledge.model_validate(row[0])
            reviewed_at = datetime.now(timezone.utc).isoformat()
            updated = record.model_copy(update={
                'review_status': request.decision,
                'reviewed_by': request.reviewer,
                'reviewed_at': reviewed_at,
            })
            passage = vector = None
            if request.decision == 'approved':
                passage, vector = self.engine.database.embed_record(updated)
            with conn.transaction():
                locked = conn.execute('''
                    SELECT review_status FROM knowledge_records WHERE id = %s FOR UPDATE
                ''', (record_id,)).fetchone()
                if not locked or locked[0] != 'pending':
                    raise HTTPException(409, 'Only pending knowledge can be reviewed')
                conn.execute('''
                    UPDATE knowledge_records
                    SET review_status = %s, content = %s, reviewed_by = %s, reviewed_at = %s
                    WHERE id = %s
                ''', (request.decision, Jsonb(updated.model_dump(mode='json')),
                      request.reviewer, reviewed_at, record_id))
                conn.execute('''
                    INSERT INTO review_events (knowledge_record_id, decision, reviewer)
                    VALUES (%s, %s, %s)
                ''', (record_id, request.decision, request.reviewer))
                if passage is not None:
                    self.engine.database.upsert_passage(conn, updated, passage, vector)
                if row[2]:
                    if request.decision == 'approved' and supports_source_case(conn, row[2], updated):
                        conn.execute('''
                            UPDATE gaps SET status = 'resolved', linked_knowledge_id = %s,
                                updated_at = now()
                            WHERE source_case_id = %s AND origin = 'source_case'
                              AND status NOT IN ('resolved', 'dismissed')
                        ''', (record_id, row[2]))
                        conn.execute('''
                            UPDATE source_case_gap_checks SET outcome = 'supported',
                                matched_knowledge_id = %s, checked_at = now()
                            WHERE source_case_id = %s
                        ''', (record_id, row[2]))
                    else:
                        another_pending = conn.execute('''
                            SELECT 1 FROM knowledge_records
                            WHERE source_case_id = %s AND review_status = 'pending' LIMIT 1
                        ''', (row[2],)).fetchone()
                        conn.execute('''
                            UPDATE gaps SET status = %s, updated_at = now()
                            WHERE source_case_id = %s AND origin = 'source_case'
                              AND status = 'awaiting_review'
                        ''', ('awaiting_review' if another_pending else 'open', row[2]))
        return updated

    def feedback(self, request):
        gap_id = str(uuid4())
        with connect() as conn:
            conn.execute('''
                INSERT INTO gaps (id, kind, question, topic, details, email)
                VALUES (%s, %s, %s, %s, %s, %s)
            ''', (gap_id, request.kind, request.question, request.topic,
                  request.details, request.email))
        return {'id': gap_id, 'status': 'saved'}

    def gaps(self):
        with connect() as conn:
            rows = conn.execute('''
                SELECT id, kind, question, topic, details, email, status,
                       linked_knowledge_id, created_at, source_case_id, origin,
                       detection_reason, suggested_question
                FROM gaps ORDER BY created_at, id
            ''').fetchall()
            messages = conn.execute('''
                SELECT gap_id, role, body, created_at
                FROM gap_messages ORDER BY created_at, id
            ''').fetchall()
        by_gap = {}
        for gap_id, role, body, created_at in messages:
            by_gap.setdefault(gap_id, []).append(GapMessage(
                role=role, text=body, created_at=created_at.isoformat()))
        return [GapRecord(id=row[0], kind=row[1], question=row[2], topic=row[3],
                          details=row[4], email=row[5], status=row[6],
                          linked_knowledge_id=row[7], created_at=row[8].isoformat(),
                          source_case_id=row[9], origin=row[10], detection_reason=row[11],
                          suggested_question=row[12],
                          messages=by_gap.get(row[0], [])) for row in rows]

    def gap_action(self, gap_id, request):
        with connect() as conn:
            with conn.transaction():
                row = conn.execute('SELECT status, source_case_id FROM gaps WHERE id = %s FOR UPDATE',
                                   (gap_id,)).fetchone()
                if not row:
                    raise HTTPException(404, 'Gap report not found')
                status = row[0]
                if status in {'resolved', 'dismissed'}:
                    raise HTTPException(409, 'Closed gaps cannot be changed')
                text = request.text.strip()
                if request.action == 'ask_clarification':
                    if status not in {'open', 'awaiting_review'} or not text:
                        raise HTTPException(422, 'An open gap and a clarification question are required')
                    next_status, role = 'awaiting_clarification', 'expert'
                elif request.action == 'reply':
                    if status != 'awaiting_clarification' or not text:
                        raise HTTPException(422, 'A reply to a pending clarification question is required')
                    next_status, role = 'open', 'reporter'
                elif request.action == 'add_expert_note':
                    if status != 'open' or not text:
                        raise HTTPException(422, 'An open gap and an expert note are required')
                    next_status, role = 'awaiting_review', 'expert'
                else:
                    if status not in {'open', 'awaiting_review'} or not request.linked_knowledge_id:
                        raise HTTPException(422, 'Link approved knowledge before resolving the gap')
                    approved = conn.execute('''
                        SELECT source_case_id, content FROM knowledge_records
                        WHERE id = %s AND review_status = 'approved'
                    ''', (request.linked_knowledge_id,)).fetchone()
                    if not approved:
                        raise HTTPException(422, 'Linked knowledge must exist and be approved')
                    if row[1] and (approved[0] != row[1] or not supports_source_case(
                            conn, row[1], Knowledge.model_validate(approved[1]))):
                        raise HTTPException(422, 'This source gap needs a matching approved interview with observed tests, a cause, and a repair')
                    next_status, role = 'resolved', None
                if role:
                    conn.execute('''
                        INSERT INTO gap_messages (gap_id, role, body) VALUES (%s, %s, %s)
                    ''', (gap_id, role, text))
                conn.execute('''
                    UPDATE gaps SET status = %s, linked_knowledge_id = %s, updated_at = now()
                    WHERE id = %s
                ''', (next_status, request.linked_knowledge_id if next_status == 'resolved' else None,
                      gap_id))
        return next(gap for gap in self.gaps() if gap.id == gap_id)

"""Conservative gap checks for reviewed source cases.

Imported text is evidence, never approved knowledge. A check may suggest a
follow-up, but only a reviewed, source-linked interview can close its gap.
"""

import logging
from uuid import uuid4

from app.db import connect
from app.schemas import ChatRequest, Knowledge

LOG = logging.getLogger(__name__)


def follow_up(fields):
    subject = fields.get('subject') or {}
    if not fields.get('reported_problem'):
        return 'What problem occurred? Please describe the symptom and when it happened.', 'missing_problem'
    if not subject.get('make') and not subject.get('model'):
        return 'What is the vehicle make and model for this reported problem?', 'missing_vehicle'
    if not subject.get('make'):
        return 'What is the vehicle make for this reported problem?', 'missing_vehicle'
    if not subject.get('model'):
        return 'What is the vehicle model for this reported problem?', 'missing_vehicle'
    if not fields.get('tests_performed'):
        return 'What diagnostic test was performed for this problem?', 'missing_test'
    if not fields.get('observed_results'):
        return 'What did that diagnostic test actually show?', 'missing_result'
    if not fields.get('confirmed_cause'):
        return 'What evidence confirmed the cause of this problem?', 'missing_cause'
    if not fields.get('repair'):
        return 'What repair was completed, and what result verified it?', 'missing_repair'
    return 'Which approved expert case supports the diagnosis and repair for this incident?', 'no_approved_match'


def _topic(fields):
    subject = fields.get('subject') or {}
    return ' · '.join(filter(None, (subject.get('make'), subject.get('model'),
                                 fields.get('component')))) or (fields.get('reported_problem') or 'Unspecified incident')[:120]


def check_case(case_id, engine):
    """Record one current assessment; a repeat check updates the same gap."""
    with connect() as conn:
        row = conn.execute('''
            SELECT c.triage_status, d.data_type, c.extracted_fields
            FROM source_cases c JOIN datasets d ON d.slug = c.dataset_slug
            WHERE c.id = %s
        ''', (case_id,)).fetchone()
        if not row:
            return 'skipped'
        status, data_type, fields = row
        linked = conn.execute('''
            SELECT id, review_status, content FROM knowledge_records
            WHERE source_case_id = %s ORDER BY created_at DESC
        ''', (case_id,)).fetchall()
    if status not in {'needs_review', 'reviewed'} or data_type == 'technician_note':
        outcome, match_id = 'skipped', None
    else:
        from app.postgres_capture import supports_source_case
        with connect() as conn:
            approved = next((item for item in linked if item[1] == 'approved' and
                             supports_source_case(conn, case_id, Knowledge.model_validate(item[2]))), None)
        if approved:
            outcome, match_id = 'supported', approved[0]
        elif any(item[1] == 'pending' for item in linked):
            outcome, match_id = 'gap', None
        else:
            subject = fields.get('subject') or {}
            if fields.get('reported_problem') and subject.get('make') and subject.get('model'):
                query = ' '.join((subject['make'], subject['model'], fields['reported_problem']))[:2000]
                matches = engine.retrieve(ChatRequest(question=query, top_k=3))
                outcome, match_id = ('supported', matches[0].id) if matches else ('gap', None)
            else:
                outcome, match_id = 'gap', None
    question, reason = follow_up(fields)
    # A claimed cause without an observed test remains an evidence gap even
    # when another approved case looks similar.
    if outcome == 'supported' and fields.get('confirmed_cause') and not fields.get('observed_results'):
        outcome, match_id = 'gap', None

    with connect() as conn, conn.transaction():
        locked = conn.execute('SELECT triage_status, extracted_fields FROM source_cases WHERE id = %s FOR UPDATE',
                              (case_id,)).fetchone()
        if not locked or locked[0] != status or locked[1] != fields:
            return 'skipped'
        conn.execute('''
            INSERT INTO source_case_gap_checks (source_case_id, outcome, matched_knowledge_id)
            VALUES (%s, %s, %s)
            ON CONFLICT (source_case_id) DO UPDATE SET
                outcome = EXCLUDED.outcome,
                matched_knowledge_id = EXCLUDED.matched_knowledge_id,
                checked_at = now()
        ''', (case_id, outcome, match_id))
        existing = conn.execute('''
            SELECT id, status FROM gaps WHERE source_case_id = %s AND origin = 'source_case'
            FOR UPDATE
        ''', (case_id,)).fetchone()
        if outcome == 'skipped' and existing and existing[1] != 'resolved':
            conn.execute('''
                UPDATE gaps SET status = 'dismissed', updated_at = now() WHERE id = %s
            ''', (existing[0],))
        if outcome == 'gap':
            pending = any(item[1] == 'pending' for item in linked)
            next_status = 'awaiting_review' if pending else 'open'
            if existing:
                if existing[1] != 'resolved':
                    conn.execute('''
                        UPDATE gaps SET topic = %s, details = %s, detection_reason = %s,
                            suggested_question = %s, status = %s, updated_at = now()
                        WHERE id = %s
                    ''', (_topic(fields), fields.get('reported_problem') or 'Problem not recorded',
                          reason, question, next_status if existing[1] != 'awaiting_clarification' else existing[1],
                          existing[0]))
            else:
                conn.execute('''
                    INSERT INTO gaps (id, source_case_id, topic, details, status, origin,
                                      detection_reason, suggested_question)
                    VALUES (%s, %s, %s, %s, %s, 'source_case', %s, %s)
                ''', (str(uuid4()), case_id, _topic(fields),
                      fields.get('reported_problem') or 'Problem not recorded', next_status,
                      reason, question))
        elif existing and existing[1] != 'resolved' and match_id:
            # A similar case is a candidate, not an automatic resolution.
            conn.execute('''
                UPDATE gaps SET detection_reason = 'possible_match',
                    suggested_question = 'Review the matching approved record before linking it.',
                    updated_at = now() WHERE id = %s
            ''', (existing[0],))
    return outcome


def scan_cases(engine, *, after='', limit=25, force=False):
    with connect() as conn:
        rows = conn.execute('''
            SELECT c.id FROM source_cases c JOIN datasets d ON d.slug = c.dataset_slug
            WHERE c.id > %s AND c.triage_status IN ('needs_review', 'reviewed')
              AND d.data_type <> 'technician_note'
              AND (%s OR NOT EXISTS (
                  SELECT 1 FROM source_case_gap_checks a WHERE a.source_case_id = c.id
              ))
            ORDER BY c.id LIMIT %s
        ''', (after if force else '', force, limit + 1)).fetchall()
    ids = [row[0] for row in rows[:limit]]
    counts = {'gap': 0, 'supported': 0, 'skipped': 0, 'failed': 0}
    for case_id in ids:
        try:
            counts[check_case(case_id, engine)] += 1
        except Exception:
            LOG.exception('Could not assess source case %s', case_id)
            counts['failed'] += 1
    with connect() as conn:
        remaining = conn.execute('''
            SELECT count(*) FROM source_cases c JOIN datasets d ON d.slug = c.dataset_slug
            WHERE c.triage_status IN ('needs_review', 'reviewed')
              AND d.data_type <> 'technician_note'
              AND NOT EXISTS (SELECT 1 FROM source_case_gap_checks a WHERE a.source_case_id = c.id)
        ''').fetchone()[0]
    return {'processed': len(ids), 'outcomes': counts, 'remaining': remaining,
            'next_cursor': ids[-1] if force and len(rows) > limit else None}


def dashboard():
    with connect() as conn:
        rows = conn.execute('SELECT status, count(*) FROM gaps GROUP BY status').fetchall()
        checked = conn.execute('''
            SELECT count(*) FROM source_case_gap_checks WHERE outcome <> 'skipped'
        ''').fetchone()[0]
        eligible = conn.execute('''
            SELECT count(*) FROM source_cases c JOIN datasets d ON d.slug = c.dataset_slug
            WHERE c.triage_status IN ('needs_review', 'reviewed')
              AND d.data_type <> 'technician_note'
        ''').fetchone()[0]
        topics = conn.execute('''
            SELECT COALESCE(NULLIF(c.extracted_fields->>'component', ''), g.topic) AS topic,
                   count(*) AS cases
            FROM gaps g LEFT JOIN source_cases c ON c.id = g.source_case_id
            WHERE g.status NOT IN ('resolved', 'dismissed')
            GROUP BY 1 ORDER BY cases DESC, topic LIMIT 8
        ''').fetchall()
    counts = {name: 0 for name in ('open', 'awaiting_clarification', 'awaiting_review', 'resolved', 'dismissed')}
    counts.update(rows)
    return {'statuses': counts, 'checked_cases': checked, 'eligible_cases': eligible,
            'recurring_topics': [{'topic': topic, 'cases': count} for topic, count in topics]}

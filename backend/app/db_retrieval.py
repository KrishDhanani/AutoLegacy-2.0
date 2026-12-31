"""Approved PostgreSQL retrieval with semantic ranking and fuzzy recovery."""

import hashlib
import re
from pathlib import PurePosixPath

from app.config import load_settings
from app.db import connect
from app.ollama import Ollama
from app.rag import (RAG, STOP_WORDS, case_clarification, clarification_context,
                     clarification_turns, matches_topic, mentions_recorded_vehicle,
                     question_with_clarification, vehicle_matches)
from app.schemas import ChatRequest, Knowledge, Source


class DatabaseRetrieval:
    def __init__(self, settings=None, ollama=None):
        self.settings = settings or load_settings()
        self.ollama = ollama or Ollama(self.settings)

    def records(self, include_pending=False):
        with connect() as conn:
            rows = conn.execute(
                'SELECT content FROM knowledge_records '
                + ('' if include_pending else "WHERE review_status = 'approved' ")
                + 'ORDER BY id'
            ).fetchall()
        return [Knowledge.model_validate(row[0]) for row in rows]

    @staticmethod
    def passage(record):
        return record.model_dump_json()

    def embed_record(self, record):
        passage = self.passage(record)
        vector = self.ollama.embed(passage)
        if len(vector) != 1024:
            raise ValueError(f'Expected a 1024-dimensional BGE-M3 vector, got {len(vector)}')
        return passage, vector

    def upsert_passage(self, conn, record, passage, vector):
        digest = hashlib.sha256(passage.encode()).hexdigest()
        conn.execute('''
            INSERT INTO knowledge_passages (
                knowledge_record_id, section_key, passage_text,
                embedding, embedding_model, content_hash
            ) VALUES (%s, 'whole_case', %s, %s::vector, %s, %s)
            ON CONFLICT (knowledge_record_id, section_key, content_hash)
            DO UPDATE SET embedding = EXCLUDED.embedding,
                          embedding_model = EXCLUDED.embedding_model
        ''', (record.id, passage, str(vector), self.settings.embedding_model, digest))
        conn.execute('''
            DELETE FROM knowledge_passages
            WHERE knowledge_record_id = %s AND section_key = 'whole_case'
              AND content_hash <> %s
        ''', (record.id, digest))

    def index(self):
        """Embed each approved demo case once; re-embed when text or model changes."""
        added = skipped = 0
        for record in self.records():
            passage = self.passage(record)
            digest = hashlib.sha256(passage.encode()).hexdigest()
            with connect() as conn:
                existing = conn.execute('''
                    SELECT 1 FROM knowledge_passages
                    WHERE knowledge_record_id = %s AND section_key = 'whole_case'
                      AND content_hash = %s AND embedding_model = %s
                      AND embedding IS NOT NULL
                ''', (record.id, digest, self.settings.embedding_model)).fetchone()
                if existing:
                    skipped += 1
                    continue
                passage, vector = self.embed_record(record)
                with conn.transaction():
                    self.upsert_passage(conn, record, passage, vector)
                added += 1
        return added, skipped

    def retrieve(self, request):
        question = question_with_clarification(request)
        records = self.records()
        eligible = {record.id: record for record in vehicle_matches(question, records)
                    if matches_topic(question, record)}
        confirmed = self.confirmed_case(request, records)
        if confirmed:
            eligible = {record_id: record for record_id, record in eligible.items()
                        if record_id == confirmed.id}
        if not eligible:
            return []
        vector = self.ollama.embed(question)
        if len(vector) != 1024:
            raise ValueError(f'Expected a 1024-dimensional BGE-M3 vector, got {len(vector)}')
        with connect() as conn:
            rows = conn.execute('''
                SELECT knowledge_record_id, min(distance) AS best_distance
                FROM (
                    SELECT knowledge_record_id, embedding <=> %s::vector AS distance
                    FROM approved_search_passages
                    WHERE knowledge_record_id = ANY(%s) AND embedding_model = %s
                ) AS candidates
                GROUP BY knowledge_record_id
                HAVING min(distance) <= %s
                ORDER BY best_distance, knowledge_record_id
                LIMIT %s
            ''', (str(vector), list(eligible), self.settings.embedding_model,
                  self.settings.max_distance, request.top_k)).fetchall()
        metadata = self.related_files([record_id for record_id, _ in rows])
        return [Source(**eligible[record_id].model_dump(), distance=distance,
                       **metadata.get(record_id, {}))
                for record_id, distance in rows]

    @staticmethod
    def related_files(record_ids):
        if not record_ids:
            return {}
        with connect() as conn:
            rows = conn.execute('''
                SELECT k.id, f.relative_path,
                       c.extracted_fields->'source_location'->>'page',
                       c.extracted_fields->'source_location'->>'section'
                FROM knowledge_records k
                JOIN source_cases c ON c.id = k.source_case_id
                JOIN ingested_files f ON f.id = c.ingested_file_id
                WHERE k.id = ANY(%s::text[])
            ''', (record_ids,)).fetchall()
        return {record_id: {
            'related_file_name': PurePosixPath(path).name,
            'related_file_path': path,
            'related_file_page': int(page) if page else None,
            'related_file_section': int(section) if section else None,
        } for record_id, path, page, section in rows}

    @staticmethod
    def confirmed_case(request, records):
        for turn in clarification_turns(request):
            reply = turn.answer.strip()
            if not re.search(r'\b(?:yes|correct|right)\b', reply, re.I) or re.search(
                    r'\b(?:no|not|different)\b', reply, re.I):
                continue
            for record in records:
                if turn.question == case_clarification(record):
                    return record
        return None

    @staticmethod
    def query_phrases(question, vehicle_terms):
        phrases = {}
        offset = 0
        for line in question.lower().splitlines():
            words = re.findall(r'[a-z0-9]+', line)
            for index, word in enumerate(words):
                if len(word) >= 4 and word not in STOP_WORDS and word not in vehicle_terms:
                    phrases.setdefault(word, (offset + index, offset + index + 1))
                if index + 1 < len(words) and word not in STOP_WORDS and words[index + 1] not in STOP_WORDS:
                    pair = word + ' ' + words[index + 1]
                    if word not in vehicle_terms and words[index + 1] not in vehicle_terms:
                        phrases.setdefault(pair, (offset + index, offset + index + 2))
            offset += len(words)
        return phrases

    def fuzzy_case(self, request):
        """Find one plausible approved case missed by strict topic matching.

        Semantic distance finds a short list; pg_trgm must independently match
        two different observed terms before the user is asked to confirm it.
        """
        records = self.records()
        user_words = clarification_context(request)
        if not mentions_recorded_vehicle(user_words, records, include_makes=True):
            return None
        allowed = {record.id: record for record in vehicle_matches(user_words, records)}
        if not allowed:
            return None
        vector = self.ollama.embed(question_with_clarification(request))
        if len(vector) != 1024:
            raise ValueError(f'Expected a 1024-dimensional BGE-M3 vector, got {len(vector)}')
        with connect() as conn:
            candidates = conn.execute('''
                SELECT knowledge_record_id, min(distance) AS best_distance
                FROM (
                    SELECT knowledge_record_id, embedding <=> %s::vector AS distance
                    FROM approved_search_passages
                    WHERE knowledge_record_id = ANY(%s) AND embedding_model = %s
                ) AS ranked
                GROUP BY knowledge_record_id
                HAVING min(distance) <= %s
                ORDER BY best_distance, knowledge_record_id
                LIMIT 8
            ''', (str(vector), list(allowed), self.settings.embedding_model,
                  self.settings.max_distance)).fetchall()
            plausible = []
            for record_id, distance in candidates:
                record = allowed[record_id]
                core = ' '.join([record.problem, *record.symptoms])
                observed = ' '.join([core, *record.operating_conditions, *record.observed_test_results])
                core_terms = {word for word in re.findall(r'[a-z0-9]+', core.lower())
                              if len(word) >= 4 and word not in STOP_WORDS}
                observed_terms = {word for word in re.findall(r'[a-z0-9]+', observed.lower())
                                  if len(word) >= 4 and word not in STOP_WORDS}
                vehicle_terms = set(re.findall(r'[a-z0-9]+', ' '.join(filter(None, (
                    record.vehicle_make, record.vehicle_model))).lower()))
                core_terms -= vehicle_terms
                observed_terms -= vehicle_terms
                phrases = self.query_phrases(user_words, vehicle_terms)
                if not phrases or not observed_terms:
                    continue
                matches = conn.execute('''
                    SELECT query.term, source.term,
                           greatest(similarity(query.term, source.term),
                                    word_similarity(query.term, source.term)) AS score
                    FROM unnest(%s::text[]) AS query(term)
                    CROSS JOIN unnest(%s::text[]) AS source(term)
                    WHERE greatest(similarity(query.term, source.term),
                                   word_similarity(query.term, source.term)) >= 0.38
                    ORDER BY score DESC, query.term, source.term
                ''', (list(phrases), list(observed_terms))).fetchall()
                used_positions = set()
                used_terms = set()
                chosen = []
                for phrase, term, score in matches:
                    positions = set(range(*phrases[phrase]))
                    if positions & used_positions or term in used_terms:
                        continue
                    used_positions.update(positions)
                    used_terms.add(term)
                    chosen.append((phrase, term, score))
                if len(chosen) < 2 or not any(term in core_terms for _, term, _ in chosen):
                    continue
                rewritten = user_words
                for phrase, term, _ in sorted(chosen, key=lambda match: -len(match[0])):
                    rewritten = re.sub(r'(?<!\w)' + re.escape(phrase) + r'(?!\w)', term,
                                       rewritten, flags=re.I)
                if not matches_topic(rewritten, record):
                    continue
                plausible.append((len(chosen), sum(score for _, _, score in chosen), -distance, record))
        if not plausible:
            return None
        plausible.sort(key=lambda item: (-item[0], -item[1], -item[2], item[3].id))
        best = plausible[0]
        if len(plausible) > 1 and plausible[1][0] == best[0] and plausible[1][1] > best[1] - 0.15:
            return None
        return best[3]


def search(question):
    return DatabaseRetrieval().retrieve(ChatRequest(question=question))


class PostgresRAG(RAG):
    """Use the existing grounded answer logic with PostgreSQL retrieval."""

    def __init__(self, settings, ollama=None):
        if settings.retrieval_method != 'dense' or settings.query_expansion != 'off':
            raise ValueError('PostgreSQL mode currently requires dense retrieval and QUERY_EXPANSION=off')
        super().__init__(settings, ollama)
        self.database = DatabaseRetrieval(settings, self.ollama)

    def records(self, include_pending=False):
        return self.database.records(include_pending)

    def retrieve(self, request, method=None, expansion=None):
        if method not in (None, 'dense') or expansion not in (None, 'off'):
            raise ValueError('PostgreSQL mode currently supports dense retrieval without expansion')
        return self.database.retrieve(request)

    def suggest_clarification(self, request, sources=None):
        turns = clarification_turns(request)
        if sources is None and len(turns) < 6 and not self.database.confirmed_case(request, self.records()):
            candidate = self.database.fuzzy_case(request)
            if candidate:
                prompt = case_clarification(candidate)
                if prompt.casefold() not in {turn.question.casefold() for turn in turns}:
                    return prompt
        return super().suggest_clarification(request, sources)

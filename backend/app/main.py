import logging
import json
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import PurePosixPath
from threading import Lock

from fastapi import FastAPI, UploadFile, File, Form, Query, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from app.config import load_settings
from app.ollama import OllamaError
from app.rag import RAG
from app.capture import Capture, Transcriber
from app.schemas import ChatRequest, ChatResponse, Knowledge, KnowledgeOption, Expert, ExpertCreate, ExpertProfile, ExpertKnowledgeSummary, ExpertResolvedGap, FeedbackInput, FeedbackReceipt, GapRecord, GapAction, GapDashboard, InterviewInput, SaveKnowledge, KnowledgeReview, SourceCaseStatus, SourceCasePage, SourceCaseSummary, SourceCaseDetail, SourceCaseTriage, SourceCaseFieldCorrection, FileBulkTriage, FileTextEdit


def create_app(settings=None, rag=None):
    settings = settings or load_settings()
    if settings.storage_backend == 'postgres':
        from app.db_retrieval import PostgresRAG
        from app.postgres_capture import PostgresCapture
        engine = rag or PostgresRAG(settings)
        capture = PostgresCapture(engine)
    else:
        engine = rag or RAG(settings)
        capture = Capture(engine)
    audio = Transcriber(settings)
    query_log_lock = Lock()

    @asynccontextmanager
    async def lifespan(_app):
        if settings.storage_backend == 'postgres':
            from app.intake_jobs import resume_jobs
            resume_jobs(engine.ollama)
        yield

    app = FastAPI(title='AutoLegacy Demo RAG', version='0.3.0',
                  description='Capture expert knowledge and retrieve grounded answers.',
                  lifespan=lifespan)
    app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins,
                       allow_methods=['GET', 'POST', 'PUT', 'DELETE'], allow_headers=['Content-Type'])

    @app.exception_handler(OllamaError)
    async def ollama_error(request, exc):
        return JSONResponse(status_code=503, content={'detail': str(exc)})

    @app.exception_handler(Exception)
    async def backend_error(request, exc):
        logging.getLogger(__name__).exception('RAG request failed')
        return JSONResponse(status_code=500, content={'detail': 'Could not process the knowledge request. Check backend logs.'})

    @app.get('/api/health')
    def health():
        if settings.storage_backend == 'postgres':
            from app.db import connect
            try:
                with connect() as conn:
                    conn.execute('SELECT 1')
            except Exception as exc:
                raise HTTPException(503, 'PostgreSQL is unavailable') from exc
        return {'status': 'ok', 'chat_model': settings.chat_model, 'embedding_model': settings.embedding_model,
                'retrieval_method': settings.retrieval_method, 'query_expansion': settings.query_expansion,
                'storage_backend': settings.storage_backend}

    @app.get('/api/knowledge', response_model=list[Knowledge])
    def knowledge():
        return engine.records()

    def require_source_store():
        if settings.storage_backend != 'postgres':
            raise HTTPException(409, 'Source case triage requires PostgreSQL mode')

    @app.post('/api/intake/file')
    async def intake_file(collection: str = Form(..., min_length=2, max_length=100),
                          relative_path: str = Form(..., min_length=1, max_length=400),
                          file: UploadFile = File(...)):
        require_source_store()
        from app.folder_intake import MAX_BYTES, ingest_file
        data = await file.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise HTTPException(413, 'File exceeds the 2 MB local intake limit')
        return await run_in_threadpool(ingest_file, collection=collection,
                                       relative_path=relative_path, data=data,
                                       ollama=engine.ollama)

    @app.post('/api/intake/csv-jobs')
    async def intake_csv_job(collection: str = Form(..., min_length=2, max_length=100),
                             relative_path: str = Form(..., min_length=1, max_length=400),
                             file: UploadFile = File(...)):
        require_source_store()
        from app.folder_intake import MAX_BYTES
        from app.intake_jobs import enqueue_csv
        data = await file.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise HTTPException(413, 'File exceeds the 2 MB local intake limit')
        return await run_in_threadpool(enqueue_csv, collection=collection,
                                       relative_path=relative_path, data=data,
                                       ollama=engine.ollama)

    @app.get('/api/intake/csv-jobs/{job_id}')
    def intake_csv_job_status(job_id: str):
        require_source_store()
        from app.intake_jobs import job_status
        return job_status(job_id)

    @app.get('/api/intake/csv-jobs')
    def intake_csv_jobs():
        require_source_store()
        from app.intake_jobs import recent_jobs
        return recent_jobs()

    @app.get('/api/intake/collections')
    def intake_collections():
        require_source_store()
        from app.file_store import collections
        return collections()

    @app.get('/api/intake/files/{file_id}')
    def intake_file_detail(file_id: str):
        require_source_store()
        from app.file_store import file_detail
        return file_detail(file_id)

    @app.post('/api/intake/files/{file_id}/triage')
    def bulk_triage_intake_file(file_id: str, request: FileBulkTriage):
        require_source_store()
        from app.file_store import bulk_triage_file
        return bulk_triage_file(file_id, request)

    @app.put('/api/intake/files/{file_id}/text')
    async def edit_intake_text(file_id: str, request: FileTextEdit):
        require_source_store()
        from app.db import connect
        from app.file_store import replace_file
        with connect() as conn:
            row = conn.execute('''
                SELECT f.file_type, d.name, f.relative_path
                FROM ingested_files f JOIN datasets d ON d.slug = f.dataset_slug
                WHERE f.id = %s
            ''', (file_id,)).fetchone()
        if not row:
            raise HTTPException(404, 'Uploaded file not found')
        if row[0] not in {'.txt', '.md', '.csv', '.json'}:
            raise HTTPException(422, 'Edit PDFs by uploading a replacement file')
        data = request.text.encode('utf-8')
        from app.folder_intake import MAX_BYTES
        if len(data) > MAX_BYTES:
            raise HTTPException(413, 'File exceeds the 2 MB local intake limit')
        if row[0] == '.csv':
            from app.intake_jobs import enqueue_csv
            return await run_in_threadpool(enqueue_csv, collection=row[1],
                                           relative_path=row[2], data=data,
                                           ollama=engine.ollama, replace_file_id=file_id,
                                           expected_hash=request.expected_hash)
        return await run_in_threadpool(replace_file, file_id, data, engine.ollama,
                                       request.expected_hash)

    @app.post('/api/intake/files/{file_id}/replace')
    async def replace_intake_file(file_id: str, expected_hash: str = Form(...),
                                  file: UploadFile = File(...)):
        require_source_store()
        from app.db import connect
        from app.folder_intake import MAX_BYTES
        from app.file_store import replace_file
        with connect() as conn:
            row = conn.execute('''
                SELECT f.relative_path, d.name
                FROM ingested_files f JOIN datasets d ON d.slug = f.dataset_slug
                WHERE f.id = %s
            ''', (file_id,)).fetchone()
        if not row:
            raise HTTPException(404, 'Uploaded file not found')
        if not file.filename or PurePosixPath(file.filename).suffix.lower() != PurePosixPath(row[0]).suffix.lower():
            raise HTTPException(422, 'Choose a replacement with the same file type')
        data = await file.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise HTTPException(413, 'File exceeds the 2 MB local intake limit')
        if PurePosixPath(row[0]).suffix.lower() == '.csv':
            from app.intake_jobs import enqueue_csv
            return await run_in_threadpool(enqueue_csv, collection=row[1],
                                           relative_path=row[0], data=data,
                                           ollama=engine.ollama, replace_file_id=file_id,
                                           expected_hash=expected_hash)
        return await run_in_threadpool(replace_file, file_id, data, engine.ollama, expected_hash)

    @app.delete('/api/intake/files/{file_id}')
    def remove_intake_file(file_id: str):
        require_source_store()
        from app.file_store import delete_file
        return delete_file(file_id)

    @app.delete('/api/intake/collections/{slug}/folder')
    def remove_intake_folder(slug: str, path: str = Query(min_length=1, max_length=400)):
        require_source_store()
        from app.file_store import delete_folder
        return delete_folder(slug, path)

    @app.delete('/api/intake/collections/{slug}')
    def remove_intake_collection(slug: str):
        require_source_store()
        from app.file_store import delete_collection
        return delete_collection(slug)

    @app.get('/api/source-cases/summary', response_model=SourceCaseSummary)
    def source_case_summary():
        require_source_store()
        from app.source_cases import summary
        return summary()

    @app.get('/api/source-cases', response_model=SourceCasePage)
    def source_cases(dataset: str | None = Query(default=None, max_length=100),
                     status: SourceCaseStatus | None = None,
                     q: str = Query(default='', max_length=100),
                     limit: int = Query(default=20, ge=1, le=50),
                     offset: int = Query(default=0, ge=0)):
        require_source_store()
        from app.source_cases import list_cases
        return list_cases(dataset=dataset, status=status, q=q.strip(), limit=limit, offset=offset)

    @app.get('/api/source-cases/{case_id}', response_model=SourceCaseDetail)
    def source_case(case_id: str):
        require_source_store()
        from app.source_cases import detail
        return detail(case_id)

    @app.post('/api/source-cases/{case_id}/triage', response_model=SourceCaseDetail)
    def triage_source_case(case_id: str, request: SourceCaseTriage):
        require_source_store()
        from app.source_cases import triage
        result = triage(case_id, request)
        try:
            from app.gap_detection import check_case
            check_case(case_id, engine)
        except Exception:
            logging.getLogger(__name__).exception('Gap assessment failed after triage for %s', case_id)
        return result

    @app.post('/api/source-cases/{case_id}/fields', response_model=SourceCaseDetail)
    def correct_source_field(case_id: str, request: SourceCaseFieldCorrection):
        require_source_store()
        from app.source_cases import correct_field
        result = correct_field(case_id, request)
        if result.triage_status in {'needs_review', 'reviewed'}:
            try:
                from app.gap_detection import check_case
                check_case(case_id, engine)
            except Exception:
                logging.getLogger(__name__).exception('Gap assessment failed after correction for %s', case_id)
        return result

    @app.get('/api/knowledge/search', response_model=list[KnowledgeOption])
    def search_knowledge(q: str = Query(default='', max_length=100),
                         source_case_id: str | None = Query(default=None, max_length=200)):
        terms = q.casefold().split()
        if not terms:
            return []
        matches = []
        for record in engine.records():
            if source_case_id and record.source_case_id != source_case_id:
                continue
            label = ' '.join(filter(None, [record.vehicle_make, record.vehicle_model, record.problem]))
            if all(term in label.casefold() for term in terms):
                matches.append((not label.casefold().startswith(q.casefold()), label.casefold(), record.id, record))
        return [KnowledgeOption(id=record.id, problem=record.problem, vehicle_make=record.vehicle_make,
                                vehicle_model=record.vehicle_model) for _, _, _, record in sorted(matches)[:20]]

    @app.post('/api/chat', response_model=ChatResponse)
    def chat(request: ChatRequest):
        entry = {'timestamp': datetime.now(timezone.utc).isoformat(),
                 'question': request.question,
                 'clarifications': [turn.model_dump() for turn in request.clarifications],
                 'clarification_question': request.clarification_question,
                 'clarification_answer': request.clarification_answer}
        try:
            result = engine.ask(request)
            entry.update({'answer': result.answer, 'insufficient_evidence': result.insufficient_evidence,
                          'next_clarification_question': result.clarification_question,
                          'source_ids': [source.id for source in result.sources]})
            return result
        except Exception as exc:
            entry['error'] = type(exc).__name__
            raise
        finally:
            try:
                with query_log_lock:
                    settings.query_log_path.parent.mkdir(parents=True, exist_ok=True)
                    with settings.query_log_path.open('a', encoding='utf-8') as stream:
                        stream.write(json.dumps(entry, ensure_ascii=False) + '\n')
            except OSError:
                logging.getLogger(__name__).exception('Could not save local query history')

    @app.get('/api/experts', response_model=list[Expert])
    def experts():
        return capture.experts()

    @app.post('/api/experts', response_model=Expert, status_code=201)
    def create_expert(request: ExpertCreate):
        return capture.create_expert(request)

    @app.get('/api/experts/{expert_id}/profile', response_model=ExpertProfile)
    def expert_profile(expert_id: str):
        expert = capture.expert(expert_id)
        summary_fields = set(ExpertKnowledgeSummary.model_fields)
        knowledge = [ExpertKnowledgeSummary.model_validate(record.model_dump(include=summary_fields))
                     for record in engine.records() if record.expert_id == expert.id]
        record_ids = {record.id for record in knowledge}
        resolved_gaps = [ExpertResolvedGap(id=gap.id, question=gap.question or gap.details,
                                           topic=gap.topic, linked_knowledge_id=gap.linked_knowledge_id)
                         for gap in capture.gaps()
                         if gap.status == 'resolved' and gap.linked_knowledge_id in record_ids]
        return ExpertProfile(expert=expert, knowledge=knowledge, resolved_gaps=resolved_gaps)

    @app.post('/api/feedback', response_model=FeedbackReceipt, status_code=201)
    def feedback(request: FeedbackInput):
        return capture.feedback(request)

    @app.get('/api/feedback', response_model=list[GapRecord])
    def gaps():
        return capture.gaps()

    @app.get('/api/gaps/dashboard', response_model=GapDashboard)
    def gap_dashboard():
        require_source_store()
        from app.gap_detection import dashboard
        return dashboard()

    @app.post('/api/gaps/scan')
    def scan_source_gaps(after: str = Query(default='', max_length=200),
                         limit: int = Query(default=25, ge=1, le=50),
                         force: bool = False):
        require_source_store()
        from app.gap_detection import scan_cases
        return scan_cases(engine, after=after, limit=limit, force=force)

    @app.post('/api/feedback/{gap_id}/actions', response_model=GapRecord)
    def gap_action(gap_id: str, request: GapAction):
        return capture.gap_action(gap_id, request)

    @app.post('/api/interview/extract', response_model=Knowledge)
    def extract(request: InterviewInput):
        return capture.draft(request)

    @app.post('/api/knowledge', response_model=Knowledge, status_code=201)
    def save(request: SaveKnowledge):
        if request.source_case_id and settings.storage_backend != 'postgres':
            raise HTTPException(409, 'Linking a source case requires PostgreSQL mode')
        return capture.save(request)

    @app.get('/api/knowledge/pending', response_model=list[Knowledge])
    def pending_knowledge():
        return capture.pending()

    @app.get('/api/knowledge/{record_id}', response_model=KnowledgeOption)
    def knowledge_option(record_id: str):
        for record in engine.records():
            if record.id == record_id:
                return KnowledgeOption(id=record.id, problem=record.problem, vehicle_make=record.vehicle_make,
                                       vehicle_model=record.vehicle_model)
        raise HTTPException(404, 'Approved knowledge record not found')

    @app.post('/api/knowledge/{record_id}/review', response_model=Knowledge)
    def review_knowledge(record_id: str, request: KnowledgeReview):
        return capture.review(record_id, request)

    @app.post('/api/transcribe')
    def transcribe(file: UploadFile = File(...)):
        return audio.transcribe(file)

    return app


app = create_app()

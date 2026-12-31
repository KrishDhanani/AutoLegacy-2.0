export type Knowledge = {
  id: string;
  problem: string;
  source_case_id?: string | null;
  expert_id?: string | null;
  expert_name?: string | null;
  experience_years?: number | null;
  vehicle_make: string | null;
  vehicle_model: string | null;
  engine_type: string | null;
  original_transcript?: string | null;
  symptoms: string[];
  operating_conditions: string[];
  possible_causes: string[];
  diagnostic_steps: string[];
  observed_test_results: string[];
  confirmed_cause: string | null;
  solution: string | null;
  expert_insight: string | null;
  common_mistakes: string[];
  safety_precautions: string[];
  source_type: 'synthetic' | 'real';
  review_status: 'draft' | 'approved' | 'pending' | 'rejected';
  reviewed_by: string | null;
  reviewed_at: string | null;
};

export type Source = Knowledge & { distance: number; related_file_name?: string | null;
  related_file_path?: string | null; related_file_page?: number | null;
  related_file_section?: number | null };
export type KnowledgeOption = Pick<Knowledge, 'id' | 'problem' | 'vehicle_make' | 'vehicle_model'>;
export type ChatResponse = { answer: string; sources: Source[]; insufficient_evidence: boolean; clarification_question: string | null };
export type ClarificationTurn = { question: string; answer: string };
export type Health = { status: string; chat_model: string; embedding_model: string; retrieval_method: 'dense' | 'hybrid'; query_expansion: 'off' | 'llm'; storage_backend: 'json' | 'postgres' };
export type Expert = { id: string; name: string; specialty: string; experience_years: number; bio: string; synthetic: boolean; photo: string | null };
export type ExpertCreate = Pick<Expert, 'name' | 'specialty' | 'experience_years' | 'bio' | 'photo'>;
export type ExpertKnowledgeSummary = Pick<Knowledge, 'id' | 'problem' | 'vehicle_make' | 'vehicle_model' | 'symptoms' | 'diagnostic_steps' | 'observed_test_results' | 'confirmed_cause' | 'solution' | 'expert_insight'>;
export type ExpertProfile = {
  expert: Expert;
  knowledge: ExpertKnowledgeSummary[];
  resolved_gaps: { id: string; question: string; topic: string; linked_knowledge_id: string }[];
};
export type KnowledgeDraft = Pick<Knowledge, 'problem' | 'vehicle_make' | 'vehicle_model' | 'engine_type' | 'symptoms' | 'operating_conditions' | 'possible_causes' | 'diagnostic_steps' | 'observed_test_results' | 'confirmed_cause' | 'solution' | 'expert_insight' | 'common_mistakes' | 'safety_precautions'>;
export type FeedbackInput = { kind: 'gap' | 'expert'; question: string; topic: string; details: string; email: string };
export type GapRecord = FeedbackInput & {
  id: string; created_at: string; status: 'open' | 'awaiting_clarification' | 'awaiting_review' | 'resolved' | 'dismissed';
  messages: { role: 'expert' | 'reporter'; text: string; created_at: string }[];
  linked_knowledge_id: string | null;
  source_case_id: string | null; origin: 'manual' | 'source_case';
  detection_reason: string | null; suggested_question: string | null;
};
export type GapDashboard = { statuses: Record<GapRecord['status'], number>;
  checked_cases: number; eligible_cases: number;
  recurring_topics: { topic: string; cases: number }[] };
export type GapScan = { processed: number; outcomes: { gap: number; supported: number; skipped: number; failed: number }; remaining: number; next_cursor: string | null };
export type GapAction = { action: 'ask_clarification' | 'reply' | 'add_expert_note' | 'resolve'; text?: string; linked_knowledge_id?: string };
export type SourceCaseStatus = 'unreviewed' | 'needs_review' | 'reviewed' | 'rejected';
export type UploadedFile = { id: string; path: string; file_type: string; content_sha256: string;
  imported_at: string; cases: number; linked_records: number; unreviewed_cases: number;
  import_status: 'queued' | 'running' | 'complete' | 'failed' | null };
export type UploadedCollection = { slug: string; name: string; files: UploadedFile[] };
export type CsvImportJob = { id: string | null; dataset_slug: string; path: string;
  status: 'queued' | 'running' | 'complete' | 'failed';
  total_rows: number; completed_rows: number; error: string | null;
  file_id: string; content_sha256: string; unreviewed_cases: number };
export type BulkTriageResult = { path: string; total_cases: number; triaged: number; unchanged: number };
export type UploadedFileDetail = Pick<UploadedFile, 'id' | 'path' | 'file_type' | 'content_sha256'> & {
  dataset_slug: string; text_content: string | null };
export type SourceCaseSummary = {
  total: number;
  statuses: Record<SourceCaseStatus, number>;
  datasets: { slug: string; name: string; data_type: string; total: number }[];
};
export type SourceCaseItem = {
  id: string; dataset_slug: string; source_record_id: string; data_type: string;
  triage_status: SourceCaseStatus; reported_problem: string | null;
  vehicle_make: string | null; vehicle_model: string | null;
};
export type SourceCasePage = { total: number; limit: number; offset: number; items: SourceCaseItem[] };
export type SourceCaseDetail = SourceCaseItem & {
  source_url: string | null; raw_text: string;
  fields: {
    subject?: { kind?: string; make?: string | null; model?: string | null; year?: string | null };
    component?: string | null; reported_problem?: string | null;
    operating_conditions?: string[]; tests_performed?: string[];
    observed_results?: string[]; confirmed_cause?: string | null;
    repair?: string | null; normalized_text?: string;
    reported_diagnosis?: string | null; recommended_repair?: string | null;
    field_evidence?: Record<string, string[]>;
    extraction_warning?: string;
    source_location?: { path: string; section: number; case: number; page?: number };
    missing_fields?: string[];
  };
  triaged_by: string | null; triaged_expert_id: string | null; triaged_at: string | null; triage_note: string;
  linked_knowledge: { id: string; problem: string; review_status: 'pending' | 'approved' | 'rejected' }[];
};

const baseUrl = (import.meta.env.VITE_API_BASE_URL || '').replace(/\/$/, '');

async function request<T>(path: string, options: RequestInit = {}): Promise<T> {
  const controller = new AbortController();
  const timer = window.setTimeout(() => controller.abort(), 240_000);
  try {
    const response = await fetch(`${baseUrl}${path}`, { ...options, signal: controller.signal });
    const body = await response.json().catch(() => null);
    if (!response.ok) {
      const detail = body?.detail;
      throw new Error(typeof detail === 'string' ? detail : Array.isArray(detail)
        ? detail.map((item: { msg: string }) => item.msg).join('; ')
        : `Backend request failed (${response.status}). Check the FastAPI server on port 8000.`);
    }
    if (body === null) throw new Error('The backend returned an unexpected response. Check the API URL.');
    return body as T;
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') {
      throw new Error('The model took too long to respond. Check Ollama and try again.');
    }
    if (error instanceof TypeError) {
      throw new Error('Cannot reach the backend. Start the FastAPI server on port 8000 and try again.');
    }
    throw error;
  } finally {
    window.clearTimeout(timer);
  }
}

export const api = {
  health: () => request<Health>('/api/health'),
  knowledge: () => request<Knowledge[]>('/api/knowledge'),
  searchKnowledge: (query: string, sourceCaseId?: string | null) => {
    const params = new URLSearchParams({ q: query });
    if (sourceCaseId) params.set('source_case_id', sourceCaseId);
    return request<KnowledgeOption[]>(`/api/knowledge/search?${params}`);
  },
  knowledgeOption: (id: string) => request<KnowledgeOption>(`/api/knowledge/${encodeURIComponent(id)}`),
  sourceCaseSummary: () => request<SourceCaseSummary>('/api/source-cases/summary'),
  importSourceFile: (collection: string, relativePath: string, file: File) => {
    const data = new FormData();
    data.append('collection', collection);
    data.append('relative_path', relativePath);
    data.append('file', file);
    return request<{ path: string; dataset_slug: string; status: 'imported' | 'unchanged'; cases: number; case_ids: string[]; file_id: string; content_sha256: string }>(
      '/api/intake/file', { method: 'POST', body: data });
  },
  bulkTriageFile: (id: string, data: { reviewer_expert_id: string; note: string; expected_hash: string; verified: true }) =>
    request<BulkTriageResult>(`/api/intake/files/${encodeURIComponent(id)}/triage`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data),
    }),
  importCsv: (collection: string, relativePath: string, file: File) => {
    const data = new FormData();
    data.append('collection', collection);
    data.append('relative_path', relativePath);
    data.append('file', file);
    return request<CsvImportJob>('/api/intake/csv-jobs', { method: 'POST', body: data });
  },
  csvImportJob: (id: string) => request<CsvImportJob>(`/api/intake/csv-jobs/${encodeURIComponent(id)}`),
  csvImportJobs: () => request<CsvImportJob[]>('/api/intake/csv-jobs'),
  uploadedCollections: () => request<UploadedCollection[]>('/api/intake/collections'),
  uploadedFile: (id: string) => request<UploadedFileDetail>(`/api/intake/files/${encodeURIComponent(id)}`),
  editUploadedText: (id: string, text: string, expectedHash: string) =>
    request(`/api/intake/files/${encodeURIComponent(id)}/text`, {
      method: 'PUT', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ text, expected_hash: expectedHash }),
    }),
  replaceUploadedFile: (id: string, file: File, expectedHash: string) => {
    const data = new FormData(); data.append('expected_hash', expectedHash); data.append('file', file);
    return request(`/api/intake/files/${encodeURIComponent(id)}/replace`, { method: 'POST', body: data });
  },
  deleteUploadedFile: (id: string) => request(`/api/intake/files/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  deleteUploadedFolder: (slug: string, path: string) =>
    request(`/api/intake/collections/${encodeURIComponent(slug)}/folder?path=${encodeURIComponent(path)}`, { method: 'DELETE' }),
  deleteUploadedCollection: (slug: string) =>
    request(`/api/intake/collections/${encodeURIComponent(slug)}`, { method: 'DELETE' }),
  sourceCases: (filters: { dataset?: string; status?: SourceCaseStatus | ''; q?: string; limit?: number; offset?: number }) => {
    const params = new URLSearchParams();
    if (filters.dataset) params.set('dataset', filters.dataset);
    if (filters.status) params.set('status', filters.status);
    if (filters.q) params.set('q', filters.q);
    params.set('limit', String(filters.limit ?? 20));
    params.set('offset', String(filters.offset ?? 0));
    return request<SourceCasePage>(`/api/source-cases?${params}`);
  },
  sourceCase: (id: string) => request<SourceCaseDetail>(`/api/source-cases/${encodeURIComponent(id)}`),
  triageSourceCase: (id: string, data: { status: Exclude<SourceCaseStatus, 'unreviewed'>; reviewer_expert_id: string; note: string }) =>
    request<SourceCaseDetail>(`/api/source-cases/${encodeURIComponent(id)}/triage`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data),
    }),
  correctSourceField: (id: string, data: { field_name: string; value: string | null; quote: string; reviewer_expert_id: string; append: boolean }) =>
    request<SourceCaseDetail>(`/api/source-cases/${encodeURIComponent(id)}/fields`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data),
    }),
  experts: () => request<Expert[]>('/api/experts'),
  expertProfile: (id: string) => request<ExpertProfile>(`/api/experts/${encodeURIComponent(id)}/profile`),
  createExpert: (data: ExpertCreate) => request<Expert>('/api/experts', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data),
  }),
  feedback: (data: FeedbackInput) => request<{ id: string; status: 'saved' }>('/api/feedback', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data),
  }),
  gaps: () => request<GapRecord[]>('/api/feedback'),
  gapDashboard: () => request<GapDashboard>('/api/gaps/dashboard'),
  scanSourceGaps: () => request<GapScan>('/api/gaps/scan?limit=25', { method: 'POST' }),
  gapAction: (id: string, data: GapAction) => request<GapRecord>(`/api/feedback/${encodeURIComponent(id)}/actions`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data),
  }),
  extract: (expert_id: string, transcript: string) => request<Knowledge>('/api/interview/extract', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ expert_id, transcript }),
  }),
  save: (expert_id: string, transcript: string, knowledge: KnowledgeDraft, source_case_id?: string) => request<Knowledge>('/api/knowledge', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ expert_id, transcript, knowledge, source_case_id }),
  }),
  pendingKnowledge: () => request<Knowledge[]>('/api/knowledge/pending'),
  reviewKnowledge: (id: string, decision: 'approved' | 'rejected', reviewer: string) => request<Knowledge>(`/api/knowledge/${encodeURIComponent(id)}/review`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ decision, reviewer }),
  }),
  transcribe: (file: File) => {
    const data = new FormData(); data.append('file', file);
    return request<{ text: string }>('/api/transcribe', { method: 'POST', body: data });
  },
  ask: (question: string, clarifications: ClarificationTurn[] = []) => request<ChatResponse>('/api/chat', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({
      question, clarifications,
    }),
  }),
};

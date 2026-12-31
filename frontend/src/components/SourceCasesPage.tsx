import React, { useEffect, useState, type FormEvent } from 'react';
import { api, type Expert, type SourceCaseDetail, type SourceCasePage, type SourceCaseStatus, type SourceCaseSummary } from '../api';
import { FolderImport } from './FolderImport';

const PAGE_SIZE = 20;
const statusNames: Record<SourceCaseStatus, string> = {
  unreviewed: 'Unreviewed', needs_review: 'Needs expert detail',
  reviewed: 'Triaged', rejected: 'Rejected',
};
const fieldNames: Record<string, string> = {
  vehicle_or_equipment: 'Vehicle or equipment', reported_problem: 'Reported problem',
  operating_conditions: 'Operating conditions', tests_performed: 'Tests performed',
  observed_results: 'Observed results', confirmed_cause: 'Confirmed cause', repair: 'Repair',
  vehicle_make: 'Vehicle make', vehicle_model: 'Vehicle model', vehicle_year: 'Vehicle year',
  component: 'Component', reported_diagnosis: 'Reported diagnosis',
  recommended_repair: 'Recommended repair',
};
const editableFields = ['vehicle_make', 'vehicle_model', 'vehicle_year', 'component',
  'reported_problem', 'operating_conditions', 'tests_performed', 'observed_results',
  'reported_diagnosis', 'confirmed_cause', 'recommended_repair', 'repair'] as const;
type EditableField = typeof editableFields[number];
const listFields = new Set<EditableField>(['operating_conditions', 'tests_performed', 'observed_results']);
function existingValue(fields: SourceCaseDetail['fields'], name: EditableField): string {
  if (name.startsWith('vehicle_')) return fields.subject?.[name.slice(8) as 'make' | 'model' | 'year'] || '';
  const value = fields[name as keyof typeof fields];
  return typeof value === 'string' ? value : Array.isArray(value) ? (value[0] || '') : '';
}

export function SourceCasesPage({ openInterview, openUploads, focusCaseId, clearFocusCase }: {
  openInterview: (source: { id: string; label: string }) => void;
  openUploads: () => void;
  focusCaseId: string | null;
  clearFocusCase: () => void;
}) {
  const [summary, setSummary] = useState<SourceCaseSummary | null>(null);
  const [page, setPage] = useState<SourceCasePage | null>(null);
  const [selected, setSelected] = useState<SourceCaseDetail | null>(null);
  const [dataset, setDataset] = useState('');
  const [status, setStatus] = useState<SourceCaseStatus | ''>('unreviewed');
  const [queryInput, setQueryInput] = useState('');
  const [query, setQuery] = useState('');
  const [offset, setOffset] = useState(0);
  const [refresh, setRefresh] = useState(0);
  const [loading, setLoading] = useState(true);
  const [detailLoading, setDetailLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [experts, setExperts] = useState<Expert[]>([]);
  const [reviewerExpertId, setReviewerExpertId] = useState('');
  const [note, setNote] = useState('');
  const [editField, setEditField] = useState<EditableField>('reported_problem');
  const [editValue, setEditValue] = useState('');
  const [editQuote, setEditQuote] = useState('');
  const [appendField, setAppendField] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');

  useEffect(() => {
    let active = true;
    api.experts().then(items => { if (active) setExperts(items); })
      .catch(issue => { if (active) setError(issue instanceof Error ? issue.message : 'Could not load experts.'); });
    return () => { active = false; };
  }, []);

  useEffect(() => {
    let active = true;
    api.sourceCaseSummary().then(result => { if (active) setSummary(result); })
      .catch(issue => { if (active) setError(issue instanceof Error ? issue.message : 'Could not load source cases.'); });
    return () => { active = false; };
  }, [refresh]);

  useEffect(() => {
    let active = true;
    setLoading(true);
    api.sourceCases({ dataset, status, q: query, limit: PAGE_SIZE, offset })
      .then(result => { if (active) setPage(result); })
      .catch(issue => { if (active) setError(issue instanceof Error ? issue.message : 'Could not load source cases.'); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [dataset, status, query, offset, refresh]);

  async function inspect(id: string, fromGap = false) {
    setSelected(null); setDetailLoading(true); setError(''); setNotice('');
    try {
      const item = await api.sourceCase(id);
      setSelected(item); setNote(item.triage_note); setReviewerExpertId(item.triaged_expert_id || '');
      if (fromGap) { setDataset(item.dataset_slug); setStatus(''); setQueryInput(item.source_record_id); setQuery(item.source_record_id); setOffset(0); }
      setEditField('reported_problem'); setEditValue(existingValue(item.fields, 'reported_problem'));
      setEditQuote(item.fields.field_evidence?.reported_problem?.[0] || ''); setAppendField(false);
    } catch (issue) { setError(issue instanceof Error ? issue.message : 'Could not open this case.'); }
    finally { setDetailLoading(false); }
  }

  useEffect(() => {
    if (focusCaseId) { void inspect(focusCaseId, true); clearFocusCase(); }
  }, [focusCaseId]);

  async function triage(next: 'needs_review' | 'reviewed' | 'rejected') {
    if (!selected || !reviewerExpertId) { setError('Select an expert before deciding.'); return; }
    if (next !== 'reviewed' && !note.trim()) { setError('Add a reason for this decision.'); return; }
    setBusy(true); setError(''); setNotice('');
    try {
      const updated = await api.triageSourceCase(selected.id, {
        status: next, reviewer_expert_id: reviewerExpertId, note: note.trim(),
      });
      setSelected(updated);
      setNotice(`${updated.source_record_id} marked ${statusNames[next].toLowerCase()}. This decision does not approve an answer.`);
      setRefresh(value => value + 1);
    } catch (issue) { setError(issue instanceof Error ? issue.message : 'Could not save the triage decision.'); }
    finally { setBusy(false); }
  }

  async function correctField(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!selected || !reviewerExpertId) { setError('Select an expert before correcting a field.'); return; }
    setBusy(true); setError(''); setNotice('');
    try {
      const updated = await api.correctSourceField(selected.id, {
        field_name: editField, value: editValue.trim() || null, quote: editQuote.trim(),
        reviewer_expert_id: reviewerExpertId, append: appendField,
      });
      setSelected(updated); setNotice(`${fieldNames[editField]} correction saved with its source quote.`);
      setRefresh(value => value + 1);
      setEditValue(existingValue(updated.fields, editField));
      setEditQuote(updated.fields.field_evidence?.[editField]?.[0] || ''); setAppendField(false);
    } catch (issue) { setError(issue instanceof Error ? issue.message : 'Could not save this correction.'); }
    finally { setBusy(false); }
  }

  function search(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setOffset(0); setQuery(queryInput.trim());
  }

  const first = page ? page.offset + 1 : 0;
  const last = page ? Math.min(page.offset + page.items.length, page.total) : 0;
  const fields = selected?.fields;
  const subject = fields?.subject;
  const subjectLabel = [subject?.make, subject?.model, subject?.year].filter(Boolean).join(' · ');
  return <main className="page-content source-page" id="intake">
    <section className="hero"><p className="eyebrow">Source case intake</p><h1>Review the evidence<br/>before it becomes knowledge.</h1><p>Imported complaints, notes, and synthetic dialogue stay separate from approved answers. Inspect what each source actually says, then record what needs follow-up.</p></section>
    <FolderImport onImported={slug => { setDataset(slug); setStatus('unreviewed'); setOffset(0); setSelected(null); setRefresh(value => value + 1); }}/>
    <div className="uploads-location"><div><strong>Manage uploaded folders and files</strong><p>View every collection, open its folders, edit or replace a file, and remove uploads on the Uploaded files page.</p></div><button type="button" className="secondary" onClick={openUploads}>View uploaded files →</button></div>
    <div className="source-intro"><p>Triaging a case means you inspected it. An expert interview still requires a separate approval before search can cite it.</p><span>Local demo: selecting an expert records attribution; it is not authentication.</span></div>
    {summary && <div className="source-stats" aria-label="Source case counts">
      <div><strong>{summary.total.toLocaleString()}</strong><span>Source cases</span></div>
      {(['unreviewed', 'needs_review', 'reviewed', 'rejected'] as const).map(key =>
        <div key={key}><strong>{summary.statuses[key].toLocaleString()}</strong><span>{statusNames[key]}</span></div>)}
    </div>}
    {error && <p className="form-error" role="alert">{error}</p>}
    {notice && <p className="resolution-notice" role="status">{notice}</p>}
    <div className="source-workspace">
      <section className="panel source-list-panel" aria-label="Imported cases">
        <div className="source-panel-heading"><div><div className="section-label">Browse imported evidence</div><h2>Source cases</h2></div><span>{page?.total.toLocaleString() ?? '…'} matching</span></div>
        <div className="source-filters">
          <label>Dataset<select value={dataset} onChange={event => { setDataset(event.target.value); setOffset(0); setSelected(null); }}>
            <option value="">All datasets</option>
            {summary?.datasets.map(item => <option value={item.slug} key={item.slug}>{item.name} ({item.total.toLocaleString()})</option>)}
          </select></label>
          <label>Triage status<select value={status} onChange={event => { setStatus(event.target.value as SourceCaseStatus | ''); setOffset(0); setSelected(null); }}>
            <option value="">All statuses</option>
            {(['unreviewed', 'needs_review', 'reviewed', 'rejected'] as const).map(key => <option value={key} key={key}>{statusNames[key]}</option>)}
          </select></label>
          <form onSubmit={search}><label>Find a case<input value={queryInput} maxLength={100} onChange={event => setQueryInput(event.target.value)} placeholder="Vehicle, source ID, or symptom"/></label><button className="secondary">Search</button></form>
        </div>
        {loading && <p role="status">Loading source cases…</p>}
        {!loading && page?.items.length === 0 && <p>No cases match these filters.</p>}
        <div className="source-list">{!loading && page?.items.map(item => <button type="button" className={`source-row ${selected?.id === item.id ? 'selected' : ''}`} key={item.id} onClick={() => inspect(item.id)}>
          <span className="source-row-top"><strong>{item.vehicle_make || item.vehicle_model ? [item.vehicle_make, item.vehicle_model].filter(Boolean).join(' ') : item.data_type.replace(/_/g, ' ')}</strong><small>{statusNames[item.triage_status]}</small></span>
          <span>{item.reported_problem || 'Read the original source to identify the problem.'}</span>
          <small>{item.dataset_slug} · {item.source_record_id}</small>
        </button>)}</div>
        {page && page.total > 0 && <div className="source-pagination"><span>{first.toLocaleString()}–{last.toLocaleString()} of {page.total.toLocaleString()}</span><div><button className="secondary" disabled={offset === 0 || loading} onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}>Previous</button><button className="secondary" disabled={last >= page.total || loading} onClick={() => setOffset(offset + PAGE_SIZE)}>Next</button></div></div>}
      </section>
      <section className="panel source-detail-panel" aria-label="Selected source case">
        {detailLoading && <p role="status">Opening case…</p>}
        {!detailLoading && !selected && <div className="source-empty"><div className="section-label">Inspect a source</div><h2>Select a case.</h2><p>Read the original text, see which fields are missing, then record a triage decision.</p></div>}
        {!detailLoading && selected && <>
          <div className="section-label">{selected.dataset_slug} · {selected.source_record_id}</div>
          <h2>{subjectLabel || selected.data_type.replace(/_/g, ' ')}</h2>
          <p className="source-status"><strong>Status:</strong> {statusNames[selected.triage_status]}{selected.triaged_by && <> · {selected.triaged_by}</>}</p>
          {fields?.source_location && <p className="source-status"><strong>Uploaded source:</strong> {fields.source_location.path}{fields.source_location.page ? ` · page ${fields.source_location.page}` : ` · section ${fields.source_location.section}`}</p>}
          {selected.triage_note && <p className="source-prior-note"><strong>Latest reviewer note:</strong> {selected.triage_note}</p>}
          {fields?.extraction_warning && <p className="form-error" role="alert">{fields.extraction_warning}</p>}
          <div className="source-fields">
            <p><strong>Reported problem</strong><span>{fields?.reported_problem || 'Not stated as one case'}</span></p>
            {fields?.component && <p><strong>Component</strong><span>{fields.component}</span></p>}
            {fields?.normalized_text && <p><strong>Normalized note</strong><span>{fields.normalized_text}</span></p>}
            {fields?.operating_conditions?.length ? <p><strong>Conditions</strong><span>{fields.operating_conditions.join('; ')}</span></p> : null}
            {fields?.tests_performed?.length ? <p><strong>Tests performed</strong><span>{fields.tests_performed.join('; ')}</span></p> : null}
            <p><strong>Observed test results</strong><span>{fields?.observed_results?.join('; ') || 'Not recorded'}</span></p>
            {fields?.reported_diagnosis && <p><strong>Reported diagnosis</strong><span>{fields.reported_diagnosis}</span></p>}
            <p><strong>Confirmed cause</strong><span>{fields?.confirmed_cause || 'Not recorded'}</span></p>
            {fields?.recommended_repair && <p><strong>Recommended repair</strong><span>{fields.recommended_repair}</span></p>}
            <p><strong>Repair</strong><span>{fields?.repair || 'Not recorded'}</span></p>
          </div>
          {fields?.field_evidence && Object.keys(fields.field_evidence).length > 0 && <details className="source-original"><summary>Show extraction evidence</summary><div className="source-evidence">{Object.entries(fields.field_evidence).map(([field, quotes]) => <p key={field}><strong>{fieldNames[field] || field.replace(/_/g, ' ')}</strong>{quotes.map((quote, index) => <q key={index}>{quote}</q>)}</p>)}</div></details>}
          <div className="source-missing"><strong>Still missing</strong><div>{fields?.missing_fields?.map(name => <span key={name}>{fieldNames[name] || name.replace(/_/g, ' ')}</span>)}</div></div>
          <details className="source-original"><summary>Read original source text</summary><pre>{selected.raw_text}</pre></details>
          {selected.source_url && <a className="source-provenance" href={selected.source_url} target="_blank" rel="noopener noreferrer">Open source reference ↗</a>}
          {selected.linked_knowledge.length > 0 && <div className="source-linked"><strong>Linked interview records</strong>{selected.linked_knowledge.map(record => <p key={record.id}>{record.problem} · {record.review_status}</p>)}</div>}
          <div className="source-triage"><h3>Record your decision</h3><p>This changes the source case’s triage status only. It never approves a repair answer.</p>
            <label>Reviewing expert<select value={reviewerExpertId} onChange={event => setReviewerExpertId(event.target.value)}><option value="">Select an expert</option>{experts.map(expert => <option key={expert.id} value={expert.id}>{expert.name}{expert.synthetic ? ' (demo)' : ''}</option>)}</select></label>
            <form className="source-correction" onSubmit={correctField}><h3>Correct an extracted field</h3><p>Use a quote copied from the original source. Your correction is recorded separately from the model extraction.</p>
              <label>Field<select value={editField} onChange={event => { const name = event.target.value as EditableField; setEditField(name); setEditValue(existingValue(selected.fields, name)); setEditQuote(selected.fields.field_evidence?.[name]?.[0] || ''); setAppendField(false); }}>{editableFields.map(name => <option value={name} key={name}>{fieldNames[name]}</option>)}</select></label>
              <label>Correct value<input value={editValue} maxLength={2000} onChange={event => setEditValue(event.target.value)} placeholder="Leave blank to clear this field"/></label>
              <label>Exact supporting quote<textarea value={editQuote} maxLength={2000} rows={2} onChange={event => setEditQuote(event.target.value)} placeholder="Paste the words from the source that support this value"/></label>
              {listFields.has(editField) && <label className="source-append"><input type="checkbox" checked={appendField} onChange={event => setAppendField(event.target.checked)}/> Add this as another item</label>}
              <button className="secondary" disabled={busy || !reviewerExpertId}>Save correction</button>
            </form>
            <label>Reason or missing detail<textarea value={note} maxLength={2000} rows={3} onChange={event => setNote(event.target.value)} placeholder="What evidence is missing, or why should this case be set aside?"/></label>
            <div className="source-triage-actions"><button className="secondary" disabled={busy} onClick={() => triage('needs_review')}>Needs expert detail</button><button className="primary" disabled={busy} onClick={() => triage('reviewed')}>Mark triaged</button><button className="secondary" disabled={busy} onClick={() => triage('rejected')}>Reject source</button></div>
          </div>
          {selected.data_type !== 'technician_note' && selected.triage_status !== 'unreviewed' && selected.triage_status !== 'rejected' && <div className="source-followup"><strong>Have an expert’s observations?</strong><p>Capture a fresh interview about this case. The complaint or dialogue alone is not a confirmed repair.</p><button className="secondary" onClick={() => openInterview({ id: selected.id, label: subjectLabel || selected.source_record_id })}>Capture follow-up interview →</button></div>}
          {selected.data_type === 'technician_note' && <p className="field-hint">MaintNorm contains industrial maintenance notes. These notes are for extraction testing and cannot be linked as automotive repair knowledge.</p>}
        </>}
      </section>
    </div>
  </main>;
}

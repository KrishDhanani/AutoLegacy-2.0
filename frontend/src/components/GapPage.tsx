import React, { useEffect, useRef, useState } from 'react';
import { api, type GapAction, type GapDashboard, type GapRecord, type KnowledgeOption } from '../api';

const labels: Record<GapRecord['status'], string> = {
  open: 'Open', awaiting_clarification: 'Awaiting clarification',
  awaiting_review: 'Needs an approved record', resolved: 'Resolved', dismissed: 'Dismissed',
};

function GapCard({ gap, update, navigate, openCase, openInterview }: { gap: GapRecord; update: (gap: GapRecord) => void; navigate: (target: string) => void; openCase: (id: string) => void; openInterview: (source: { id: string; label: string }) => void }) {
  const [text, setText] = useState('');
  const [linked, setLinked] = useState('');
  const [query, setQuery] = useState('');
  const [results, setResults] = useState<KnowledgeOption[]>([]);
  const [selected, setSelected] = useState<KnowledgeOption | null>(null);
  const [otherSelected, setOtherSelected] = useState(false);
  const [linkedTitle, setLinkedTitle] = useState('');
  const [searchBusy, setSearchBusy] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  useEffect(() => {
    if (!gap.linked_knowledge_id) return;
    api.knowledgeOption(gap.linked_knowledge_id).then(item => setLinkedTitle(item.problem)).catch(() => setLinkedTitle(gap.linked_knowledge_id || ''));
  }, [gap.linked_knowledge_id]);
  useEffect(() => {
    if (selected || otherSelected || query.trim().length < 2) { setResults([]); setSearchBusy(false); return; }
    setResults([]); setSearchBusy(true);
    let active = true;
    const timer = window.setTimeout(() => {
      api.searchKnowledge(query.trim(), gap.source_case_id).then(items => { if (active) setResults(items); })
        .catch(issue => { if (active) setError(issue instanceof Error ? issue.message : 'Could not search approved records.'); })
        .finally(() => { if (active) setSearchBusy(false); });
    }, 250);
    return () => { active = false; window.clearTimeout(timer); };
  }, [query, selected, otherSelected, gap.source_case_id]);
  async function act(action: GapAction['action']) {
    setBusy(true); setError('');
    try {
      const result = await api.gapAction(gap.id, { action, text: text.trim(), linked_knowledge_id: linked || undefined });
      update(result); setText('');
    } catch (issue) { setError(issue instanceof Error ? issue.message : 'Could not update the report.'); }
    finally { setBusy(false); }
  }
  return <article className="panel gap-card"><div className={`gap-status gap-status-${gap.status}`}>{labels[gap.status]}</div><h2>{gap.topic}</h2>
    {gap.source_case_id && <div className="gap-source-links"><span>Detected from a triaged source case</span><button type="button" className="text-button" onClick={() => openCase(gap.source_case_id!)}>Inspect source case →</button><button type="button" className="text-button" onClick={() => openInterview({ id: gap.source_case_id!, label: gap.topic })}>Capture linked interview →</button></div>}
    {gap.status === 'awaiting_review' && <p className="gap-next-step"><strong>What happens next:</strong> {gap.source_case_id ? 'Review the linked expert interview. Approval resolves this gap only if the interview documents matching diagnostic steps, observed results, a confirmed cause, and a repair.' : 'The expert note has been saved. Capture a case with observed tests and a supported conclusion, submit it for review, then select the approved record below.'}</p>}
    {gap.status === 'open' && <p className="gap-next-step"><strong>Next step:</strong> Ask for a missing detail or capture knowledge that answers this report. {gap.source_case_id ? 'The approved interview must be linked to this source case.' : 'Resolve it only after selecting a relevant approved record below.'}</p>}
    {gap.status === 'awaiting_clarification' && <p className="gap-next-step"><strong>Next step:</strong> The reporter should answer the expert’s latest question below. This demo does not send notifications.</p>}
    {gap.question && <p><strong>Original question:</strong> {gap.question}</p>}<p>{gap.details}</p>
    {gap.suggested_question && !['resolved', 'dismissed'].includes(gap.status) && <p className="gap-suggestion"><strong>Suggested follow-up:</strong> {gap.suggested_question} <button type="button" className="text-button" onClick={() => setText(gap.suggested_question || '')}>Use this question</button></p>}
    {gap.messages.map((message, index) => <p className="gap-message" key={`${message.created_at}-${index}`}><strong>{message.role === 'expert' ? 'Expert' : 'Reporter'}:</strong> {message.text}</p>)}
    {gap.linked_knowledge_id && <p><strong>Linked knowledge:</strong> {linkedTitle || gap.linked_knowledge_id}</p>}
    {!['resolved', 'dismissed'].includes(gap.status) && <div className="gap-actions">
      <label>{gap.status === 'awaiting_clarification' ? 'Your clarification' : 'Expert question or note'}<textarea rows={3} value={text} onChange={event => setText(event.target.value)} placeholder={gap.status === 'awaiting_clarification' ? 'Answer the expert’s question' : 'Ask for a missing detail or record what needs review'}/></label>
      {gap.source_case_id && <p className="field-hint">Messages here do not change the source case or create approved knowledge. Record new expert findings in a linked interview.</p>}
      {gap.status === 'awaiting_clarification' ? <button className="primary" disabled={busy || !text.trim()} onClick={() => act('reply')}>Send clarification</button> : <div className="review-actions">
        <button className="secondary" disabled={busy || !text.trim()} onClick={() => act('ask_clarification')}>Ask for clarification</button>
        {gap.status === 'open' && <button className="secondary" disabled={busy || !text.trim()} onClick={() => act('add_expert_note')}>Add expert note</button>}
      </div>}
      {gap.status !== 'awaiting_clarification' && <div className="gap-resolution">
        <p className="field-hint">{gap.source_case_id ? 'Choose only an approved interview linked to this source case. A qualifying approval normally closes this gap automatically.' : 'Link a relevant approved record to close this report and keep its answer in the resolved history.'}</p>
        <label>Approved knowledge record
          <input value={query} onChange={event => { setQuery(event.target.value); setSelected(null); setOtherSelected(false); setLinked(''); }} placeholder="Search vehicle or problem" aria-label="Search approved knowledge records" autoComplete="off" />
        </label>
        {selected && <p className="field-hint">Selected: {[selected.vehicle_make, selected.vehicle_model, selected.problem].filter(Boolean).join(' · ')}</p>}
        {!selected && !otherSelected && query.trim().length >= 2 && <div className="knowledge-search-results" role="group" aria-label="Matching approved records">
          {searchBusy && <p>Searching…</p>}
          {!searchBusy && !results.length && <p>No matching approved records.</p>}
          {!searchBusy && results.map(item => <button type="button" className="secondary" key={item.id} onClick={() => { setSelected(item); setOtherSelected(false); setLinked(item.id); setQuery([item.vehicle_make, item.vehicle_model, item.problem].filter(Boolean).join(' · ')); }}>
            {[item.vehicle_make, item.vehicle_model, item.problem].filter(Boolean).join(' · ')}
          </button>)}
        </div>}
        {!otherSelected && <button type="button" className="secondary knowledge-other-option" onClick={() => { setOtherSelected(true); setSelected(null); setLinked(''); }}>Other — no suitable approved record</button>}
        {otherSelected && <div className="knowledge-other-state" role="status"><strong>Other: no approved answer selected.</strong><p>This gap stays open. Capture the expert’s tests, observed results, confirmed cause, and repair, then submit that interview for review. A note or clarification message alone cannot resolve it.</p><div className="review-actions"><button type="button" className="primary" onClick={() => gap.source_case_id ? openInterview({ id: gap.source_case_id, label: gap.topic }) : navigate('interview')}>{gap.source_case_id ? 'Capture linked interview →' : 'Capture interview →'}</button><button type="button" className="secondary" onClick={() => { setOtherSelected(false); setQuery(''); }}>Search approved records again</button></div></div>}
        <button className="primary" disabled={busy || !linked} onClick={() => act('resolve')}>Link and resolve</button>
        {!otherSelected && <p className="field-hint">Link and resolve marks this report answered and records which approved case supports it. It does not edit the case or train the model.</p>}
      </div>}
      {error && <p className="form-error" role="alert">{error}</p>}
    </div>}
  </article>;
}

export function GapPage({ navigate, openCase, openInterview }: { navigate: (target: string) => void; openCase: (id: string) => void; openInterview: (source: { id: string; label: string }) => void }) {
  const [gaps, setGaps] = useState<GapRecord[]>([]);
  const [dashboard, setDashboard] = useState<GapDashboard | null>(null);
  const [filter, setFilter] = useState<'active' | GapRecord['status']>('active');
  const [scanning, setScanning] = useState(false);
  const [scanNotice, setScanNotice] = useState('');
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);
  const [resolutionNotice, setResolutionNotice] = useState('');
  const noticeTimer = useRef<number | null>(null);
  useEffect(() => {
    api.gaps().then(setGaps)
      .catch(issue => setError(issue instanceof Error ? issue.message : 'Could not load reports.'))
      .finally(() => setLoading(false));
    api.gapDashboard().then(setDashboard).catch(() => setDashboard(null));
    return () => { if (noticeTimer.current !== null) window.clearTimeout(noticeTimer.current); };
  }, []);
  function updateGap(updated: GapRecord) {
    setGaps(items => items.map(item => item.id === updated.id ? updated : item));
    api.gapDashboard().then(setDashboard).catch(() => {});
    if (updated.status === 'resolved') {
      setResolutionNotice(`Resolved: ${updated.topic}. The report is linked to approved knowledge.`);
      if (noticeTimer.current !== null) window.clearTimeout(noticeTimer.current);
      noticeTimer.current = window.setTimeout(() => { setResolutionNotice(''); noticeTimer.current = null; }, 5000);
    }
  }
  const activeGaps = gaps.filter(gap => !['resolved', 'dismissed'].includes(gap.status));
  const visibleGaps = filter === 'active' ? activeGaps : gaps.filter(gap => gap.status === filter);
  async function scan() {
    setScanning(true); setError(''); setScanNotice('');
    try {
      const result = await api.scanSourceGaps();
      setScanNotice(`Checked ${result.processed} triaged cases: ${result.outcomes.gap} possible gaps, ${result.outcomes.supported} with a possible approved match${result.outcomes.failed ? `, ${result.outcomes.failed} checks failed` : ''}. ${result.remaining ? `${result.remaining} still unchecked.` : 'All triaged cases have been checked.'}`);
      const [items, totals] = await Promise.all([api.gaps(), api.gapDashboard()]);
      setGaps(items); setDashboard(totals);
    } catch (issue) { setError(issue instanceof Error ? issue.message : 'Could not scan cases.'); }
    finally { setScanning(false); }
  }
  return <main className="page-content gap-page" id="gaps"><section className="hero"><p className="eyebrow">Knowledge gaps</p><h1>Follow each report<br/>through to an answer.</h1><p>Experts can ask for clarification. A report is resolved only after it links to approved knowledge.</p></section>
    <div className="workflow-strip" aria-label="Gap workflow"><span><b>01</b> Report a missing detail</span><span><b>02</b> Clarify with an expert</span><span><b>03</b> Link approved knowledge</span></div>
    <p className="field-hint">This is a local demo without accounts or notifications. The reporter must return to this page to see and answer an expert’s question.</p>
    {dashboard && <section className="gap-dashboard" aria-label="Gap dashboard">
      <div className="gap-dashboard-stats">{(['open', 'awaiting_clarification', 'awaiting_review', 'resolved', 'dismissed'] as const).map(status => <button key={status} type="button" className={filter === status ? 'selected' : ''} onClick={() => setFilter(status)}><strong>{dashboard.statuses[status]}</strong><span>{labels[status]}</span></button>)}</div>
      <div className="gap-scan"><p><strong>{dashboard.checked_cases} of {dashboard.eligible_cases}</strong> triaged automotive cases checked. Single-case triage checks automatically; scan existing triaged cases in batches.</p><button type="button" className="secondary" disabled={scanning || dashboard.checked_cases >= dashboard.eligible_cases} onClick={scan}>{scanning ? 'Checking cases…' : 'Scan next 25 cases'}</button></div>
      {!!dashboard.recurring_topics.length && <div className="gap-topics"><strong>Recurring open topics</strong><ul>{dashboard.recurring_topics.map(item => <li key={item.topic}>{item.topic} <span>{item.cases}</span></li>)}</ul></div>}
    </section>}
    {scanNotice && <p className="resolution-notice" role="status">{scanNotice}</p>}
    {error && <p className="form-error" role="alert">{error}</p>}
    {resolutionNotice && <p className="resolution-notice" role="status">{resolutionNotice}</p>}
    <button className="secondary" onClick={() => navigate('interview')}>Capture or review knowledge</button>
    <div className="gap-filters"><button type="button" className={filter === 'active' ? 'selected' : ''} onClick={() => setFilter('active')}>Active reports ({activeGaps.length})</button><button type="button" className={filter === 'resolved' ? 'selected' : ''} onClick={() => setFilter('resolved')}>Resolved history ({gaps.filter(gap => gap.status === 'resolved').length})</button><button type="button" className={filter === 'dismissed' ? 'selected' : ''} onClick={() => setFilter('dismissed')}>Dismissed ({gaps.filter(gap => gap.status === 'dismissed').length})</button></div>
    {loading && <p role="status">Loading reports…</p>}
    {!loading && !gaps.length && !error && <p>No reports yet. Submit one from the search page.</p>}
    {!loading && !!gaps.length && !activeGaps.length && !resolutionNotice && <p className="field-hint">No open reports. Resolved reports are kept in the project history.</p>}
    <div className="gap-list">{visibleGaps.map(gap => <GapCard key={gap.id} gap={gap} navigate={navigate} openCase={openCase} openInterview={openInterview} update={updateGap}/>)}</div>
  </main>;
}

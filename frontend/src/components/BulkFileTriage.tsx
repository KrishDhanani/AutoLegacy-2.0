import React, { useState, type FormEvent } from 'react';
import { api, type BulkTriageResult, type Expert } from '../api';

export function BulkFileTriage({ fileId, path, contentHash, count, experts, onTriaged }: {
  fileId: string; path: string; contentHash: string; count: number; experts: Expert[];
  onTriaged: (result: BulkTriageResult) => void;
}) {
  const [reviewerExpertId, setReviewerExpertId] = useState('');
  const [note, setNote] = useState('');
  const [verified, setVerified] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [result, setResult] = useState('');

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!verified || !reviewerExpertId || !note.trim()) return;
    setBusy(true); setError(''); setResult('');
    try {
      const outcome = await api.bulkTriageFile(fileId, {
        reviewer_expert_id: reviewerExpertId, note: note.trim(), expected_hash: contentHash, verified: true,
      });
      setResult(`${outcome.triaged} case${outcome.triaged === 1 ? '' : 's'} marked triaged. ${outcome.unchanged} already had a decision.`);
      onTriaged(outcome);
    } catch (issue) {
      setError(issue instanceof Error ? issue.message : 'Could not triage this file.');
    } finally { setBusy(false); }
  }

  return <details className="bulk-file-triage">
    <summary>Mark all {count} unreviewed case{count === 1 ? '' : 's'} in this file triaged</summary>
    <p>Use this for a file you have already verified. It records a decision for each unreviewed case in {path}. Cases with an earlier decision are left as they are. Search answers still require approved knowledge.</p>
    <form onSubmit={submit}>
      <label>Reviewing expert<select value={reviewerExpertId} onChange={event => setReviewerExpertId(event.target.value)}><option value="">Select an expert</option>{experts.map(expert => <option key={expert.id} value={expert.id}>{expert.name}{expert.synthetic ? ' (demo)' : ''}</option>)}</select></label>
      <label>How was this file verified?<textarea value={note} maxLength={2000} rows={2} onChange={event => setNote(event.target.value)} placeholder="e.g. Checked against signed workshop records"/></label>
      <label className="source-append"><input type="checkbox" checked={verified} onChange={event => setVerified(event.target.checked)}/> I checked this file and accept bulk triage for its extracted cases.</label>
      <button type="submit" className="primary" disabled={busy || !verified || !reviewerExpertId || note.trim().length < 5}>{busy ? 'Marking cases…' : `Mark ${count} cases triaged`}</button>
    </form>
    {result && <p role="status" className="folder-result">{result}</p>}
    {error && <p role="alert" className="form-error">{error}</p>}
  </details>;
}

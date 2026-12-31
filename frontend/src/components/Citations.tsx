import type { Expert, Source } from '../api';

function expertName(source: Source, experts: Expert[]): string {
  return experts.find(expert => expert.id === source.expert_id)?.name
    || source.expert_name
    || 'Expert not recorded';
}

function vehicleName(source: Source, short = false): string {
  const model = short ? source.vehicle_model?.split('(')[0].trim() : source.vehicle_model;
  return [source.vehicle_make, model].filter(Boolean).join(' ') || 'Vehicle not recorded';
}

function citationLabel(source: Source, experts: Expert[]): string {
  const file = source.related_file_name
    ? ` · ${source.related_file_name}${source.related_file_page ? `, p. ${source.related_file_page}` : source.related_file_section ? `, section ${source.related_file_section}` : ''}`
    : '';
  return `${expertName(source, experts)} · ${vehicleName(source, true)}${file}`;
}

function cleanAnswer(answer: string, sources: Source[]): string {
  const footer = answer.match(/\n+Sources:\s*((?:\[[^\]\n]+\]\s*)+)$/i);
  if (!footer) return answer;
  const ids = [...footer[1].matchAll(/\[([^\]]+)\]/g)].map(match => match[1]);
  return ids.length && ids.every(id => sources.some(source => source.id === id))
    ? answer.slice(0, footer.index).trimEnd()
    : answer;
}

function jumpToSource(id: string) {
  const target = document.getElementById(`source-${id}`);
  target?.scrollIntoView({ behavior: 'smooth', block: 'center' });
  target?.focus({ preventScroll: true });
}

function CitationButton({ source, number, experts }: { source: Source; number: number; experts: Expert[] }) {
  return <button type="button" className="citation-button" onClick={() => jumpToSource(source.id)}
    aria-label={`View source ${number}: ${citationLabel(source, experts)}, ${source.problem}`}>
    <span className="citation-number">{number}</span>{citationLabel(source, experts)}
  </button>;
}

export function CitedAnswer({ answer, sources, experts }: { answer: string; sources: Source[]; experts: Expert[] }) {
  const text = cleanAnswer(answer, sources);
  const parts = text.split(/(\[[^\[\]\n]+\])/g);
  let hasInlineCitation = false;
  const rendered = parts.map((part, index) => {
    const id = /^\[([^\[\]\n]+)\]$/.exec(part)?.[1];
    const number = sources.findIndex(source => source.id === id);
    if (number < 0) return part;
    hasInlineCitation = true;
    return <CitationButton key={`${id}-${index}`} source={sources[number]} number={number + 1} experts={experts}/>;
  });
  return <>
    <p className="answer-copy">{rendered}</p>
    {!hasInlineCitation && sources.length > 0 && <div className="answer-source-row">
      <span>Evidence used</span>
      {sources.map((source, index) => <CitationButton key={source.id} source={source} number={index + 1} experts={experts}/>)}
    </div>}
  </>;
}

const evidenceFields = [
  ['Symptoms', 'symptoms'],
  ['Operating conditions', 'operating_conditions'],
  ['Observed test results', 'observed_test_results'],
  ['Checks considered', 'diagnostic_steps'],
] as const;

export function SourceCard({ source, number, experts }: { source: Source; number: number; experts: Expert[] }) {
  const expert = expertName(source, experts);
  const details = evidenceFields.map(([label, key]) => [label, source[key]] as const)
    .filter(([, values]) => values.length > 0);
  return <li className="citation-source" id={`source-${source.id}`} tabIndex={-1}>
    <div className="citation-source-top"><span className="citation-source-number">{number}</span>
      <span className="citation-source-type">{source.source_type === 'synthetic' ? 'Synthetic example' : 'Submitted interview'}</span>
    </div>
    <h3>{source.problem}</h3>
    <p><strong>Vehicle:</strong> {vehicleName(source)}{source.engine_type ? ` · ${source.engine_type}` : ''}</p>
    <p><strong>Expert:</strong> {expert}</p>
    {source.related_file_path && <p><strong>Related uploaded file:</strong> {source.related_file_path}{source.related_file_page ? ` · page ${source.related_file_page}` : source.related_file_section ? ` · section ${source.related_file_section}` : ''}</p>}
    {source.confirmed_cause && <p><strong>Confirmed in this case:</strong> {source.confirmed_cause}</p>}
    <details className="citation-source-details"><summary>Inspect supporting details</summary>
      {details.map(([label, values]) => <div key={label}><strong>{label}</strong><ul>{values.map((value, index) => <li key={`${label}-${index}`}>{value}</li>)}</ul></div>)}
      {source.solution && <p><strong>Recorded solution:</strong> {source.solution}</p>}
      {source.reviewed_at && <p><strong>Reviewed:</strong> {new Date(source.reviewed_at).toLocaleDateString()}</p>}
      <p className="citation-record-id"><strong>Internal record ID:</strong> {source.id}</p>
    </details>
  </li>;
}

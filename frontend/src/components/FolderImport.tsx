import React, { useEffect, useRef, useState, type ChangeEvent, type DragEvent, type FormEvent } from 'react';
import { api, type CsvImportJob, type Expert } from '../api';
import { BulkFileTriage } from './BulkFileTriage';

type SelectedFile = { file: File; path: string };
type ReviewableFile = { file_id: string; path: string; dataset_slug: string;
  content_sha256: string; unreviewed_cases: number };
type DirectoryReader = { readEntries: (success: (entries: BrowserEntry[]) => void, failure?: (error: Error) => void) => void };
type BrowserEntry = {
  name: string; isFile: boolean; isDirectory: boolean;
  file?: (success: (file: File) => void, failure?: (error: Error) => void) => void;
  createReader?: () => DirectoryReader;
};

const supported = /\.(txt|md|csv|json|pdf)$/i;
const jobStorageKey = 'autolegacy-csv-import-jobs';

function savedJobs(): CsvImportJob[] {
  try { return JSON.parse(localStorage.getItem(jobStorageKey) || '[]') as CsvImportJob[]; }
  catch { return []; }
}

async function entryFiles(entry: BrowserEntry, parent = ''): Promise<SelectedFile[]> {
  const path = parent ? `${parent}/${entry.name}` : entry.name;
  if (entry.isFile && entry.file) {
    const file = await new Promise<File>((resolve, reject) => entry.file!(resolve, reject));
    return [{ file, path }];
  }
  if (!entry.isDirectory || !entry.createReader) return [];
  const reader = entry.createReader();
  const children: BrowserEntry[] = [];
  while (true) {
    const batch = await new Promise<BrowserEntry[]>((resolve, reject) => reader.readEntries(resolve, reject));
    if (!batch.length) break;
    children.push(...batch);
  }
  return (await Promise.all(children.map(child => entryFiles(child, path)))).flat();
}

export function FolderImport({ onImported }: { onImported: (datasetSlug: string) => void }) {
  const folderInput = useRef<HTMLInputElement | null>(null);
  const filesInput = useRef<HTMLInputElement | null>(null);
  const [collection, setCollection] = useState('Workshop documents');
  const [files, setFiles] = useState<SelectedFile[]>([]);
  const [skipped, setSkipped] = useState(0);
  const [running, setRunning] = useState(false);
  const [progress, setProgress] = useState('');
  const [result, setResult] = useState('');
  const [errors, setErrors] = useState<string[]>([]);
  const [csvJobs, setCsvJobs] = useState<CsvImportJob[]>(savedJobs);
  const [experts, setExperts] = useState<Expert[]>([]);
  const [reviewableFiles, setReviewableFiles] = useState<ReviewableFile[]>([]);
  const onImportedRef = useRef(onImported);
  onImportedRef.current = onImported;

  useEffect(() => {
    localStorage.setItem(jobStorageKey, JSON.stringify(csvJobs));
  }, [csvJobs]);

  useEffect(() => {
    let active = true;
    api.experts().then(items => { if (active) setExperts(items); }).catch(() => { /* Review controls remain unavailable. */ });
    api.csvImportJobs().then(jobs => {
      if (active) setCsvJobs(current => {
        const byId = new Map(current.map(job => [job.id, job]));
        jobs.forEach(job => byId.set(job.id, job));
        return [...byId.values()];
      });
    }).catch(() => { /* The individual upload will show its own error. */ });
    async function refresh() {
      const pending = savedJobs().filter(job => job.id && (job.status === 'queued' || job.status === 'running'));
      if (!pending.length) return;
      const updated = await Promise.all(pending.map(async job => {
        try { return await api.csvImportJob(job.id!); }
        catch { return job; }
      }));
      if (!active) return;
      setCsvJobs(current => current.map(job => updated.find(item => item.id === job.id) || job));
      updated.filter(job => job.status === 'complete').forEach(job => onImportedRef.current(job.dataset_slug));
    }
    void refresh();
    const timer = window.setInterval(() => { void refresh(); }, 3000);
    return () => { active = false; window.clearInterval(timer); };
  }, []);

  function addFiles(items: SelectedFile[]) {
    const accepted = items.filter(item => supported.test(item.path));
    setSkipped(count => count + items.length - accepted.length);
    setFiles(current => {
      const byPath = new Map(current.map(item => [item.path, item]));
      accepted.forEach(item => byPath.set(item.path, item));
      return [...byPath.values()].sort((a, b) => a.path.localeCompare(b.path));
    });
    setResult(''); setErrors([]);
  }

  function choose(event: ChangeEvent<HTMLInputElement>) {
    addFiles(Array.from(event.target.files || []).map(file => ({
      file, path: (file as File & { webkitRelativePath?: string }).webkitRelativePath || file.name,
    })));
    event.target.value = '';
  }

  async function drop(event: DragEvent<HTMLDivElement>) {
    event.preventDefault();
    try {
      const entries = Array.from(event.dataTransfer.items).map(item =>
        item.webkitGetAsEntry?.()).filter(Boolean) as BrowserEntry[];
      if (entries.length) addFiles((await Promise.all(entries.map(item => entryFiles(item)))).flat());
      else addFiles(Array.from(event.dataTransfer.files).map(file => ({ file, path: file.name })));
    } catch { setErrors(['Could not read the dropped folder. Use Choose folder instead.']); }
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!files.length || !collection.trim()) return;
    setRunning(true); setErrors([]); setResult('');
    const failures: string[] = [];
    let imported = 0, unchanged = 0, cases = 0, queued = 0, datasetSlug = '';
    for (let index = 0; index < files.length; index++) {
      const item = files[index];
      setProgress(`Reading ${index + 1} of ${files.length}: ${item.path}`);
      try {
        if (/\.csv$/i.test(item.path)) {
          const job = await api.importCsv(collection.trim(), item.path, item.file);
          datasetSlug = job.dataset_slug;
          setCsvJobs(current => [...current.filter(existing => existing.id !== job.id || !job.id), job]);
          if (job.status === 'complete') unchanged++; else queued++;
        } else {
          const outcome = await api.importSourceFile(collection.trim(), item.path, item.file);
          datasetSlug = outcome.dataset_slug;
          if (outcome.status === 'imported') {
            imported++; cases += outcome.cases;
            setReviewableFiles(current => [...current.filter(file => file.file_id !== outcome.file_id), {
              file_id: outcome.file_id, path: outcome.path,
              dataset_slug: outcome.dataset_slug,
              content_sha256: outcome.content_sha256, unreviewed_cases: outcome.cases,
            }]);
          }
          else unchanged++;
        }
      } catch (issue) {
        failures.push(`${item.path}: ${issue instanceof Error ? issue.message : 'Import failed'}`);
      }
    }
    setRunning(false); setProgress(''); setErrors(failures);
    setResult(`${imported} file${imported === 1 ? '' : 's'} imported, ${cases} case${cases === 1 ? '' : 's'} added; ${queued} CSV import${queued === 1 ? '' : 's'} started; ${unchanged} unchanged; ${failures.length} failed.`);
    if (datasetSlug) onImported(datasetSlug);
  }

  return <section className="panel folder-import" aria-label="Import company documents">
    <div className="section-label">Local document intake</div>
    <h2>Bring in a folder.</h2>
    <p>Drop folders or choose them below. AutoLegacy reads supported documents with the local model, saves the original text and quoted evidence, then adds unreviewed cases to this page.</p>
    <p className="field-hint">Text, Markdown, CSV (up to 1,000 rows), JSON, and text-based PDF. Files are sent to this local server and local Ollama. CSV rows are processed in the background. Scanned PDFs need OCR.</p>
    <form onSubmit={submit}>
      <label>Collection name<input value={collection} maxLength={100} disabled={running} onChange={event => setCollection(event.target.value)} placeholder="e.g. North workshop records"/></label>
      <div className="folder-drop" onDragOver={event => event.preventDefault()} onDrop={drop}>
        <strong>Drop folders or files here</strong><span>Nested folder paths are preserved.</span>
        <div><button type="button" className="secondary" disabled={running} onClick={() => folderInput.current?.click()}>Choose folder</button><button type="button" className="secondary" disabled={running} onClick={() => filesInput.current?.click()}>Choose files</button></div>
        <input ref={element => { folderInput.current = element; element?.setAttribute('webkitdirectory', ''); }} type="file" multiple hidden onChange={choose}/>
        <input ref={filesInput} type="file" multiple accept=".txt,.md,.csv,.json,.pdf" hidden onChange={choose}/>
      </div>
      {files.length > 0 && <div className="folder-selection"><strong>{files.length} selected file{files.length === 1 ? '' : 's'}</strong><button type="button" className="text-button" disabled={running} onClick={() => { setFiles([]); setSkipped(0); }}>Clear selection</button><ul>{files.slice(0, 5).map(item => <li key={item.path}>{item.path}</li>)}</ul>{files.length > 5 && <small>and {files.length - 5} more</small>}</div>}
      {skipped > 0 && <p className="field-hint">{skipped} unsupported file{skipped === 1 ? ' was' : 's were'} skipped.</p>}
      <button className="primary" disabled={running || !files.length || collection.trim().length < 2}>{running ? 'Importing…' : 'Extract into Case intake'}</button>
    </form>
    {progress && <p role="status" className="folder-progress">{progress}</p>}
    {csvJobs.length > 0 && <div className="folder-selection" aria-label="CSV import progress"><strong>CSV imports</strong><ul>{csvJobs.map(job => <li key={job.id || `${job.dataset_slug}/${job.path}`}>
      {job.path}: {job.completed_rows} of {job.total_rows} rows · {job.status}
      {job.status === 'complete' && job.unreviewed_cases > 0 && job.file_id && <BulkFileTriage fileId={job.file_id} path={job.path} experts={experts}
        contentHash={job.content_sha256} count={job.unreviewed_cases} onTriaged={outcome => {
          setCsvJobs(current => current.map(item => item.id === job.id ? {
            ...item, unreviewed_cases: Math.max(0, item.unreviewed_cases - outcome.triaged),
          } : item));
          onImportedRef.current(job.dataset_slug);
        }}/>}
      {job.error && <> · {job.error} <button type="button" className="text-button" onClick={() => setCsvJobs(current => current.filter(item => item.id !== job.id))}>Dismiss</button></>}
    </li>)}</ul></div>}
    {reviewableFiles.filter(file => file.unreviewed_cases > 0).map(file => <div className="folder-selection" key={file.file_id}>
      <strong>{file.path} imported</strong>
      <BulkFileTriage fileId={file.file_id} path={file.path} contentHash={file.content_sha256} experts={experts}
        count={file.unreviewed_cases} onTriaged={outcome => {
          setReviewableFiles(current => current.map(item => item.file_id === file.file_id ? {
            ...item, unreviewed_cases: Math.max(0, item.unreviewed_cases - outcome.triaged),
          } : item));
          onImportedRef.current(file.dataset_slug);
        }}/>
    </div>)}
    {result && <p role="status" className="folder-result">{result}</p>}
    {errors.length > 0 && <div className="form-error" role="alert"><strong>Some files need attention:</strong><ul>{errors.slice(0, 10).map((error, index) => <li key={index}>{error}</li>)}</ul></div>}
  </section>;
}

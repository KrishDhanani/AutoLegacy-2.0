import React, { useEffect, useRef, useState } from 'react';
import { api, type CsvImportJob, type Expert, type UploadedCollection, type UploadedFile, type UploadedFileDetail } from '../api';
import { BulkFileTriage } from './BulkFileTriage';

type Folder = { name: string; path: string; folders: Map<string, Folder>; files: UploadedFile[] };

function tree(files: UploadedFile[]): Folder {
  const root: Folder = { name: '', path: '', folders: new Map(), files: [] };
  for (const file of files) {
    const parts = file.path.split('/');
    let node = root;
    for (const name of parts.slice(0, -1)) {
      if (!node.folders.has(name)) node.folders.set(name, {
        name, path: node.path ? `${node.path}/${name}` : name,
        folders: new Map(), files: [],
      });
      node = node.folders.get(name)!;
    }
    node.files.push(file);
  }
  return root;
}

function FolderItems({ node, collection, selectedId, choose, removeFolder, removeFile, busy }: {
  node: Folder; collection: UploadedCollection; selectedId: string | null;
  choose: (file: UploadedFile) => void; removeFolder: (slug: string, path: string) => void;
  removeFile: (file: UploadedFile) => void; busy: boolean;
}) {
  return <ul className="upload-tree">
    {[...node.folders.values()].map(folder => <li key={folder.path}>
      <details><summary><span>▣ {folder.name}</span><button type="button" className="text-button" disabled={busy}
        onClick={event => { event.preventDefault(); event.stopPropagation(); removeFolder(collection.slug, folder.path); }}>Delete folder</button></summary>
        <FolderItems node={folder} collection={collection} selectedId={selectedId} choose={choose}
          removeFolder={removeFolder} removeFile={removeFile} busy={busy}/>
      </details>
    </li>)}
    {node.files.map(file => <li key={file.id} className="upload-file-row">
      <button type="button" className={selectedId === file.id ? 'selected' : ''} onClick={() => choose(file)}>{file.path.split('/').slice(-1)[0]}</button>
      <button type="button" className="text-button" disabled={busy} onClick={() => removeFile(file)}>Delete</button>
    </li>)}
  </ul>;
}

export function UploadedFilesPanel({ refresh, onChanged }: { refresh: number; onChanged: () => void }) {
  const [collections, setCollections] = useState<UploadedCollection[]>([]);
  const [experts, setExperts] = useState<Expert[]>([]);
  const [selected, setSelected] = useState<UploadedFile | null>(null);
  const [detail, setDetail] = useState<UploadedFileDetail | null>(null);
  const [text, setText] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');
  const [query, setQuery] = useState('');
  const [visibleCount, setVisibleCount] = useState(200);
  const replacementInput = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    let active = true;
    api.experts().then(items => { if (active) setExperts(items); })
      .catch(issue => { if (active) setError(issue instanceof Error ? issue.message : 'Could not load experts.'); });
    api.uploadedCollections().then(items => { if (active) setCollections(items); })
      .catch(issue => { if (active) setError(issue instanceof Error ? issue.message : 'Could not list uploaded files.'); });
    return () => { active = false; };
  }, [refresh]);

  async function choose(file: UploadedFile) {
    setSelected(file); setDetail(null); setError(''); setMessage('');
    try {
      const item = await api.uploadedFile(file.id);
      setDetail(item); setText(item.text_content || '');
    } catch (issue) { setError(issue instanceof Error ? issue.message : 'Could not open this file.'); }
  }

  async function perform(action: () => Promise<unknown>, success: string) {
    setBusy(true); setError(''); setMessage('');
    try {
      const outcome = await action();
      if (outcome && typeof outcome === 'object' && 'total_rows' in outcome) {
        const job = outcome as CsvImportJob;
        const key = 'autolegacy-csv-import-jobs';
        let saved: CsvImportJob[] = [];
        try { saved = JSON.parse(localStorage.getItem(key) || '[]') as CsvImportJob[]; } catch { /* Reset invalid local progress. */ }
        localStorage.setItem(key, JSON.stringify([...saved.filter(item => item.id !== job.id), job]));
        setMessage(`${job.path} extraction ${job.status === 'complete' ? 'is complete' : 'started'}. View row progress in Case intake.`);
      } else setMessage(success);
      setSelected(null); setDetail(null); onChanged();
    } catch (issue) { setError(issue instanceof Error ? issue.message : 'Could not update this upload.'); }
    finally { setBusy(false); }
  }

  function removeFile(file: UploadedFile) {
    if (!window.confirm(`Delete ${file.path} and its ${file.cases} extracted case(s), ${file.linked_records} linked record(s), and related gap links from this database?`)) return;
    void perform(() => api.deleteUploadedFile(file.id), `${file.path} deleted.`);
  }

  function removeFolder(slug: string, path: string) {
    if (!window.confirm(`Delete folder ${path} and every uploaded file, extracted case, linked record, and gap link inside it?`)) return;
    void perform(() => api.deleteUploadedFolder(slug, path), `${path} deleted.`);
  }

  function removeCollection(collection: UploadedCollection) {
    if (!window.confirm(`Delete collection ${collection.name} and all ${collection.files.length} uploaded file(s), their cases, linked records, and gap links?`)) return;
    void perform(() => api.deleteUploadedCollection(collection.slug), `${collection.name} deleted.`);
  }

  function saveText() {
    if (!detail || !text.trim()) return;
    if (!window.confirm('Save these changes? Previous extracted cases and any linked approved records or gap links from this file will be removed and re-extracted.')) return;
    void perform(() => api.editUploadedText(detail.id, text, detail.content_sha256), `${detail.path} re-extracted.`);
  }

  function replaceFile(file: File | undefined) {
    if (!detail || !file) return;
    if (!window.confirm('Replace this upload? Previous extracted cases and any linked approved records or gap links from this file will be removed and re-extracted.')) return;
    void perform(() => api.replaceUploadedFile(detail.id, file, detail.content_sha256), `${detail.path} replaced and re-extracted.`);
  }

  const filtered = collections.map(collection => ({
    ...collection,
    files: collection.files.filter(file => file.path.toLocaleLowerCase().includes(query.trim().toLocaleLowerCase())),
  })).filter(collection => collection.files.length > 0);
  const hasMore = filtered.some(collection => collection.files.length > visibleCount);

  return <section className="panel uploaded-files" aria-label="Uploaded folders and files">
    <div className="section-label">Your local collections</div>
    <h2>Uploaded files.</h2>
    <p>These are copies stored in AutoLegacy. Editing or deleting them does not change the originals on your computer.</p>
    <div className="upload-manager-layout">
      <div className="upload-manager-browser">
        <label>Find an uploaded file<input value={query} onChange={event => { setQuery(event.target.value); setVisibleCount(200); }} placeholder="Search file names or folder paths"/></label>
        {collections.length === 0 && <p className="field-hint">No folders uploaded yet. Add one from Case intake.</p>}
        {collections.length > 0 && filtered.length === 0 && <p className="field-hint">No uploaded file matches this search.</p>}
        {filtered.map(collection => <details key={`${collection.slug}-${Boolean(query)}`} open className="upload-collection">
          <summary><strong>{collection.name} <small>({collection.files.length} file{collection.files.length === 1 ? '' : 's'})</small></strong><button type="button" className="text-button" disabled={busy}
            onClick={event => { event.preventDefault(); event.stopPropagation(); removeCollection(collections.find(item => item.slug === collection.slug) || collection); }}>Delete collection</button></summary>
          {query.trim() ? <ul className="upload-tree upload-search-results">{collection.files.slice(0, visibleCount).map(file => <li key={file.id} className="upload-file-row">
            <button type="button" className={selected?.id === file.id ? 'selected' : ''} onClick={() => choose(file)}>{file.path}</button>
            <button type="button" className="text-button" disabled={busy} onClick={() => removeFile(file)}>Delete</button>
          </li>)}</ul> : <FolderItems node={tree(collection.files.slice(0, visibleCount))} collection={collection} selectedId={selected?.id || null}
            choose={choose} removeFolder={removeFolder} removeFile={removeFile} busy={busy}/>}
        </details>)}
        {hasMore && <button type="button" className="secondary" onClick={() => setVisibleCount(count => count + 200)}>Show more files</button>}
      </div>
      <div className="upload-manager-editor">
    {selected ? <div className="uploaded-file-detail">
      <h3>{selected.path}</h3>
      <p>{selected.cases} extracted case(s) · {selected.linked_records} linked record(s)</p>
      {detail && selected.unreviewed_cases > 0 && (selected.import_status === null || selected.import_status === 'complete') &&
        <BulkFileTriage fileId={detail.id} path={detail.path} contentHash={detail.content_sha256} experts={experts}
          count={selected.unreviewed_cases} onTriaged={outcome => {
            setSelected(current => current ? { ...current, unreviewed_cases: Math.max(0, current.unreviewed_cases - outcome.triaged) } : null);
            onChanged();
          }}/>}
      {selected.import_status && selected.import_status !== 'complete' && <p>Finish CSV extraction before bulk triage.</p>}
      {detail && <>
        {detail.text_content !== null && <label>Stored file text<textarea value={text} onChange={event => setText(event.target.value)} rows={10} maxLength={2_000_000} disabled={busy}/></label>}
        {detail.text_content !== null && <button type="button" className="secondary" disabled={busy || text === detail.text_content || !text.trim()} onClick={saveText}>Save and re-extract</button>}
        <button type="button" className="secondary" disabled={busy} onClick={() => replacementInput.current?.click()}>Replace file</button>
        <input ref={replacementInput} type="file" hidden accept={detail.file_type} onChange={event => { replaceFile(event.target.files?.[0]); event.target.value = ''; }}/>
      </>}
    </div> : <div className="upload-editor-empty"><strong>Select a file to inspect it.</strong><p>Text files can be edited here. PDFs can be replaced with a corrected PDF.</p></div>}
      </div>
    </div>
    {busy && <p role="status">Updating uploaded files…</p>}
    {message && <p role="status" className="folder-result">{message}</p>}
    {error && <p role="alert" className="form-error">{error}</p>}
  </section>;
}

export function UploadedFilesPage({ navigate }: { navigate: (target: string) => void }) {
  const [refresh, setRefresh] = useState(0);
  return <main className="page-content source-page uploads-page" id="uploads">
    <section className="hero"><p className="eyebrow">Local document library</p><h1>Your uploaded<br/>folders and files.</h1><p>Browse what AutoLegacy has stored, search within your collections, and correct or remove an upload when its source changes.</p></section>
    <div className="uploads-page-actions"><button type="button" className="secondary" onClick={() => navigate('intake')}>← Back to Case intake</button></div>
    <UploadedFilesPanel refresh={refresh} onChanged={() => setRefresh(value => value + 1)}/>
  </main>;
}

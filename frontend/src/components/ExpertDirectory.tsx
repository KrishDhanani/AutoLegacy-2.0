import React, { useEffect, useState, type ChangeEvent, type FormEvent } from 'react';
import { api, type Expert, type ExpertCreate, type ExpertProfile } from '../api';

const emptyExpert: ExpertCreate = { name: '', specialty: '', experience_years: 0, bio: '', photo: null };

export function ExpertPortrait({ expert }: { expert: Expert }) {
  const initials = expert.name.split(/\s+/).filter(Boolean).slice(0, 2).map(part => part[0]).join('').toUpperCase();
  return <div className="expert-portrait">{expert.photo ? <img src={expert.photo} alt={`${expert.name} profile`} /> : <span aria-hidden="true">{initials}</span>}</div>;
}

export function ExpertDirectory({ experts, onCreated, interview, error, retry }: {
  experts: Expert[]; onCreated: (expert: Expert) => void; interview: (expert: Expert) => void;
  error: string; retry: () => void;
}) {
  const [form, setForm] = useState<ExpertCreate>(emptyExpert);
  const [photoError, setPhotoError] = useState('');
  const [saveError, setSaveError] = useState('');
  const [notice, setNotice] = useState('');
  const [saving, setSaving] = useState(false);
  const [selectedExpertId, setSelectedExpertId] = useState<string | null>(null);
  const [profile, setProfile] = useState<ExpertProfile | null>(null);
  const [profileError, setProfileError] = useState('');
  const [profileRequest, setProfileRequest] = useState(0);

  useEffect(() => {
    if (!selectedExpertId) return;
    let active = true;
    api.expertProfile(selectedExpertId).then(result => {
      if (active) { setProfile(result); setProfileError(''); }
    }).catch(issue => {
      if (active) setProfileError(issue instanceof Error ? issue.message : 'Could not load this expert profile.');
    });
    return () => { active = false; };
  }, [selectedExpertId, profileRequest]);

  function showProfile(expert: Expert) {
    setProfile(null);
    setProfileError('');
    setSelectedExpertId(expert.id);
    window.scrollTo({ top: 0, behavior: 'smooth' });
  }

  async function choosePhoto(event: ChangeEvent<HTMLInputElement>) {
    setPhotoError('');
    const file = event.target.files?.[0];
    if (!file) { setForm(current => ({ ...current, photo: null })); return; }
    if (!['image/jpeg', 'image/png', 'image/webp'].includes(file.type) || file.size > 512_000) {
      setPhotoError('Choose a JPEG, PNG, or WebP photo under 500 KB.');
      setForm(current => ({ ...current, photo: null }));
      event.target.value = '';
      return;
    }
    const reader = new FileReader();
    reader.onload = () => setForm(current => ({ ...current, photo: typeof reader.result === 'string' ? reader.result : null }));
    reader.onerror = () => setPhotoError('Could not read the selected photo.');
    reader.readAsDataURL(file);
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const fileInput = event.currentTarget.querySelector<HTMLInputElement>('input[type="file"]');
    setSaving(true); setSaveError(''); setNotice('');
    try {
      const created = await api.createExpert({ ...form, name: form.name.trim(), specialty: form.specialty.trim(), bio: form.bio.trim() });
      onCreated(created);
      setForm(emptyExpert);
      if (fileInput) fileInput.value = '';
      setNotice(`${created.name} was added to the expert directory.`);
    } catch (issue) {
      setSaveError(issue instanceof Error ? issue.message : 'Could not add the expert.');
    } finally { setSaving(false); }
  }

  if (selectedExpertId) {
    const selected = experts.find(expert => expert.id === selectedExpertId);
    const displayedExpert = profile?.expert || selected;
    const records = new Map(profile?.knowledge.map(record => [record.id, record]) || []);
    return <section id="experts" className="expert-directory expert-profile-page">
      <button className="expert-back" onClick={() => setSelectedExpertId(null)}>← All experts</button>
      {displayedExpert && <div className="expert-profile-header panel">
        <ExpertPortrait expert={displayedExpert}/>
        <div><div className="section-label">Expert profile</div><h1>{displayedExpert.name}</h1>
          <p className="expert-specialty">{displayedExpert.specialty} · {displayedExpert.experience_years} years of experience</p>
          <p>{displayedExpert.bio}</p></div>
        <button className="secondary" onClick={() => interview(displayedExpert)}>Interview this expert</button>
      </div>}
      {profileError && <p className="form-error" role="alert">{profileError} <button className="text-button" onClick={() => setProfileRequest(value => value + 1)}>Retry</button></p>}
      {!profile && !profileError && <p role="status">Loading approved knowledge and resolved gaps…</p>}
      {profile && <>
        <section className="expert-profile-section" aria-labelledby="resolved-gap-heading">
          <div className="section-label">Resolved knowledge gaps · {profile.resolved_gaps.length}</div>
          <h2 id="resolved-gap-heading">Gap reports linked to this expert.</h2>
          {profile.resolved_gaps.length ? <div className="expert-contribution-grid">{profile.resolved_gaps.map(gap => {
            const linked = records.get(gap.linked_knowledge_id);
            return <article className="panel expert-contribution" key={gap.id}>
              <span className="expert-contribution-tag">Marked resolved</span><p className="expert-contribution-source">Original question</p><h3>{gap.question}</h3>
              {linked && <><p className="expert-contribution-source">Linked approved case: {linked.problem}</p>
                <div className="expert-contribution-answer"><strong>Recorded outcome</strong>
                  {linked.confirmed_cause && <p><b>Confirmed cause:</b> {linked.confirmed_cause}</p>}
                  {linked.solution && <p><b>Resolution:</b> {linked.solution}</p>}
                  {!linked.confirmed_cause && !linked.solution && <p>This gap is marked resolved, but the linked record does not document a confirmed cause or fix.</p>}
                  {linked.observed_test_results.length > 0 && <p><b>Recorded test results:</b> {linked.observed_test_results.join('; ')}</p>}
                </div></>}
            </article>;
          })}</div> : <p className="expert-profile-empty">No resolved knowledge gaps are linked to this expert’s approved records yet.</p>}
        </section>
        <section className="expert-profile-section" aria-labelledby="approved-knowledge-heading">
          <div className="section-label">Approved knowledge · {profile.knowledge.length}</div>
          <h2 id="approved-knowledge-heading">Recorded workshop knowledge.</h2>
          {profile.knowledge.length ? <div className="expert-contribution-grid">{profile.knowledge.map(record => <article className="panel expert-contribution" key={record.id}>
            <span className="expert-contribution-tag">Approved case</span><h3>{record.problem}</h3>
            {(record.vehicle_make || record.vehicle_model) && <p className="expert-contribution-source">{[record.vehicle_make, record.vehicle_model].filter(Boolean).join(' ')}</p>}
            {record.symptoms.length > 0 && <p><b>Observed:</b> {record.symptoms.join('; ')}</p>}
            {record.observed_test_results.length > 0 && <p><b>Test results:</b> {record.observed_test_results.join('; ')}</p>}
            {record.diagnostic_steps.length > 0 && <p><b>Diagnostic steps:</b> {record.diagnostic_steps.join('; ')}</p>}
            {record.confirmed_cause && <p><b>Confirmed cause:</b> {record.confirmed_cause}</p>}
            {record.solution && <p><b>Resolution:</b> {record.solution}</p>}
            {record.expert_insight && <p><b>Expert insight:</b> {record.expert_insight}</p>}
          </article>)}</div> : <p className="expert-profile-empty">This expert has no approved knowledge records yet. Interview notes appear here after review and approval.</p>}
        </section>
      </>}
    </section>;
  }

  return <section id="experts" className="expert-directory">
    <div className="section-label">Our expert network</div><h1>Meet the people behind the know-how.</h1>
    <p className="directory-intro">Add an expert profile, then capture their practical knowledge in an interview.</p>
    <form className="panel expert-create" onSubmit={submit}>
      <div className="section-label">Add an expert</div>
      <div className="expert-create-fields">
        <label>Full name<input required minLength={2} maxLength={100} value={form.name} onChange={event => setForm({ ...form, name: event.target.value })} placeholder="e.g. Alex Morgan" /></label>
        <label>Specialty<input required minLength={2} maxLength={100} value={form.specialty} onChange={event => setForm({ ...form, specialty: event.target.value })} placeholder="e.g. Vehicle electrical" /></label>
        <label>Years of experience<input required type="number" min={0} max={80} value={form.experience_years} onChange={event => setForm({ ...form, experience_years: Number(event.target.value) })} /></label>
        <label>Profile photo (optional)<input type="file" accept="image/jpeg,image/png,image/webp" onChange={choosePhoto} /> <small>Displayed in a round crop · JPEG, PNG, or WebP · under 500 KB</small></label>
      </div>
      <label>Short bio<textarea required minLength={10} maxLength={1000} rows={3} value={form.bio} onChange={event => setForm({ ...form, bio: event.target.value })} placeholder="Describe this expert’s practical experience." /></label>
      {photoError && <p className="form-error" role="alert">{photoError}</p>}
      {saveError && <p className="form-error" role="alert">{saveError}</p>}
      {notice && <p className="extract-success" role="status">{notice}</p>}
      <button className="primary" disabled={saving || !!photoError}>{saving ? 'Adding expert…' : 'Add expert'}</button>
    </form>
    <div className="section-label expert-list-label">All experts · {experts.length}</div>
    {error && <p className="form-error" role="alert">{error} <button className="text-button" onClick={retry}>Retry</button></p>}
    {!experts.length && !error && <p role="status">Loading experts…</p>}
    <div className="expert-grid">{experts.map(expert => <article className="panel directory-card" key={expert.id}>
      <div className="expert-card-heading"><button className="expert-portrait-link" onClick={() => showProfile(expert)} aria-label={`View ${expert.name}'s profile`}><ExpertPortrait expert={expert}/></button><span className="synthetic-label">{expert.synthetic ? 'Synthetic profile' : 'Added expert'}</span></div>
      <h3><button className="expert-name-link" onClick={() => showProfile(expert)}>{expert.name}</button></h3><p className="expert-specialty">{expert.specialty} · {expert.experience_years} years</p><p>{expert.bio}</p>
      <div className="expert-directory-actions"><button className="secondary" onClick={() => showProfile(expert)}>View profile</button><button className="secondary" onClick={() => interview(expert)}>Interview this expert</button></div>
    </article>)}</div>
  </section>;
}

import { useEffect, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { apiRequest } from '../api.js';

function DisplayValue({ children }) {
  return children || 'Not provided';
}

export default function CandidateDetails() {
  const { candidateId } = useParams();
  const [candidate, setCandidate] = useState(null);
  const [error, setError] = useState('');

  useEffect(() => {
    let active = true;
    apiRequest(`/api/candidates/${encodeURIComponent(candidateId)}`)
      .then((payload) => {
        if (active) setCandidate(payload.candidate);
      })
      .catch((requestError) => {
        if (active) setError(requestError.message);
      });
    return () => {
      active = false;
    };
  }, [candidateId]);

  if (error) {
    return (
      <section className="details-page">
        <Link className="back-link" to="/">← Back to search</Link>
        <p className="form-error" role="alert">{error}</p>
      </section>
    );
  }
  if (!candidate) return <p className="loading-state">Loading candidate…</p>;

  const timeline = candidate.timeline_json?.length
    ? candidate.timeline_json
    : candidate.employment_history;

  return (
    <section className="details-page">
      <Link className="back-link" to="/">← Back to search</Link>
      <div className="detail-hero panel">
        <div className="detail-identity">
          <div className="avatar avatar-large" aria-hidden="true">
            {candidate.name.trim().charAt(0).toUpperCase()}
          </div>
          <div>
            <div className="eyebrow">CANDIDATE PROFILE</div>
            <h1>{candidate.name}</h1>
            <p className="detail-role">
              <DisplayValue>{candidate.current_role}</DisplayValue>
              {candidate.current_company && <> · {candidate.current_company}</>}
            </p>
          </div>
        </div>
        <div className="detail-score">
          <strong>{candidate.final_score ?? '—'}</strong>
          <span>{candidate.recommendation || 'Not scored'}</span>
        </div>
      </div>

      <div className="detail-grid">
        <div className="detail-main">
          <section className="panel detail-section">
            <h2>About</h2>
            <p className="preserve-lines">
              <DisplayValue>{candidate.about}</DisplayValue>
            </p>
          </section>

          <section className="panel detail-section">
            <h2>Employment history</h2>
            {timeline.length ? (
              <ol className="timeline">
                {timeline.map((job, index) => (
                  <li className="timeline-item" key={`${job.company}-${job.role}-${index}`}>
                    <span className="timeline-dot" aria-hidden="true" />
                    <div className="timeline-content">
                      <h3><DisplayValue>{job.role}</DisplayValue></h3>
                      <strong><DisplayValue>{job.company}</DisplayValue></strong>
                      <p className="timeline-dates">
                        {job.start_date || 'Start date unavailable'} – {job.end_date || 'Present'}
                        {job.duration && ` · ${job.duration}`}
                      </p>
                      {job.description && <p>{job.description}</p>}
                    </div>
                  </li>
                ))}
              </ol>
            ) : (
              <p>No employment history was provided.</p>
            )}
          </section>
        </div>

        <aside className="detail-side">
          <section className="panel detail-section">
            <h2>Profile</h2>
            <dl className="profile-facts">
              <div><dt>Current role</dt><dd><DisplayValue>{candidate.current_role}</DisplayValue></dd></div>
              <div><dt>Current company</dt><dd><DisplayValue>{candidate.current_company}</DisplayValue></dd></div>
              <div><dt>Location</dt><dd><DisplayValue>{candidate.work_location}</DisplayValue></dd></div>
              <div>
                <dt>Skills</dt>
                <dd>
                  {candidate.skills?.length
                    ? candidate.skills.join(', ')
                    : 'Not provided'}
                </dd>
              </div>
              <div>
                <dt>Total experience</dt>
                <dd>
                  {candidate.total_experience_years == null
                    ? 'Not provided'
                    : `${candidate.total_experience_years} years`}
                </dd>
              </div>
            </dl>
            {candidate.source_url && (
              <a className="source-link" href={candidate.source_url} target="_blank" rel="noreferrer">
                Open source profile ↗
              </a>
            )}
            {candidate.consent_source && (
              <p className="timeline-dates">Source: {candidate.consent_source}</p>
            )}
          </section>

          <section className="panel detail-section">
            <h2>AI assessment</h2>
            {candidate.ai_score != null && (
              <p className="timeline-dates">AI role score: {candidate.ai_score}/100</p>
            )}
            <p className="preserve-lines">
              <DisplayValue>{candidate.ai_summary || candidate.summary}</DisplayValue>
            </p>
            <h3 className="assessment-heading">Strengths</h3>
            {candidate.strengths.length ? (
              <ul className="assessment-list">
                {candidate.strengths.map((item, index) => <li key={index}>{item}</li>)}
              </ul>
            ) : <p>No strengths were identified from the supplied data.</p>}

            <h3 className="assessment-heading">Concerns</h3>
            {candidate.concerns.length ? (
              <ul className="assessment-list concern-list">
                {candidate.concerns.map((item, index) => <li key={index}>{item}</li>)}
              </ul>
            ) : <p>No concerns were identified from the supplied data.</p>}

            <h3 className="assessment-heading">Why should we select this candidate?</h3>
            <p className="preserve-lines">
              <DisplayValue>{candidate.selection_reason}</DisplayValue>
            </p>
          </section>
        </aside>
      </div>
    </section>
  );
}

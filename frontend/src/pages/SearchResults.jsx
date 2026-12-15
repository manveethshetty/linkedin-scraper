import { useEffect, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { apiRequest } from '../api.js';

function CandidateCard({ candidate }) {
  return (
    <Link
      className="candidate-card panel"
      to={`/candidates/${candidate.candidate_id}`}
      aria-label={`View ${candidate.name}`}
    >
      <div className="candidate-card-main">
        <div className="avatar" aria-hidden="true">
          {(candidate.name || '?').trim().charAt(0).toUpperCase()}
        </div>
        <div className="candidate-heading">
          <h2>{candidate.name}</h2>
          <p>{candidate.current_role || 'Current role not provided'}</p>
          <div className="candidate-company">
            {candidate.current_company || 'Company not provided'}
          </div>
        </div>
      </div>
      <div className="candidate-card-meta">
        <div className="candidate-fact">
          <span>LOCATION</span>
          <strong>{candidate.work_location || 'Not provided'}</strong>
        </div>
        <div className="candidate-fact">
          <span>EXPERIENCE</span>
          <strong>
            {candidate.total_experience_years == null
              ? 'Not provided'
              : `${candidate.total_experience_years} years`}
          </strong>
        </div>
        <div className="recommendation">
          <span className="score">{candidate.final_score}</span>
          <span>
            <strong>{candidate.recommendation}</strong>
            <small>Match score</small>
          </span>
        </div>
      </div>
    </Link>
  );
}

const ACTIVE_STATUSES = ['queued', 'running'];
const POLL_INTERVAL_MS = 5000;

function RunStatus({ run }) {
  if (!run || run.status === 'completed') return null;

  if (ACTIVE_STATUSES.includes(run.status)) {
    return (
      <div className="run-status panel" role="status">
        <h2>{run.status === 'queued' ? 'Search queued' : 'Search in progress'}</h2>
        <p>
          Profiles are visited at a human pace, so a full run can take 30 minutes or
          more. You can leave this page; candidates appear here once their
          profiles are collected and assessed.
        </p>
        {run.message && <p className="run-detail">{run.message}</p>}
      </div>
    );
  }

  if (run.status === 'verification_required') {
    return (
      <div className="run-status panel warning" role="alert">
        <h2>LinkedIn needs manual verification</h2>
        <p>{run.message}</p>
        <p>Scheduled daily searches are paused until a search is started from here again.</p>
      </div>
    );
  }

  return (
    <div className="run-status panel error" role="alert">
      <h2>The last search run did not finish</h2>
      <p>{run.message || 'Unknown error.'}</p>
    </div>
  );
}

export default function SearchResults() {
  const { searchId } = useParams();
  const [result, setResult] = useState(null);
  const [error, setError] = useState('');

  useEffect(() => {
    let active = true;
    let timer = null;

    function load() {
      apiRequest(`/api/search/${encodeURIComponent(searchId)}/candidates`)
        .then((payload) => {
          if (!active) return;
          setResult(payload);
          setError('');
          if (payload.run && ACTIVE_STATUSES.includes(payload.run.status)) {
            timer = setTimeout(load, POLL_INTERVAL_MS);
          }
        })
        .catch((requestError) => {
          if (!active) return;
          setError(requestError.message);
          // Keep polling through brief backend restarts while a run is active.
          timer = setTimeout(load, POLL_INTERVAL_MS * 2);
        });
    }

    load();
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [searchId]);

  if (error && !result) {
    return (
      <section className="results-page">
        <Link className="back-link" to="/">← New search</Link>
        <p className="form-error" role="alert">{error}</p>
      </section>
    );
  }
  if (!result) return <p className="loading-state">Loading candidates…</p>;

  const { criteria, candidates, run } = result;
  const running = run && ACTIVE_STATUSES.includes(run.status);
  return (
    <section className="results-page">
      <Link className="back-link" to="/">← New search</Link>
      <div className="results-title-row">
        <div>
          <div className="eyebrow">SEARCH RESULTS</div>
          <h1>{criteria.technical_role}</h1>
          <p className="page-intro">
            {criteria.minimum_experience}+ years · {criteria.work_location}
          </p>
        </div>
        <div className="result-count">
          <strong>{candidates.length}</strong>
          <span>candidates</span>
        </div>
      </div>

      <RunStatus run={run} />

      {candidates.length ? (
        <div className="candidate-list">
          {candidates.map((candidate) => (
            <CandidateCard key={candidate.candidate_id} candidate={candidate} />
          ))}
        </div>
      ) : (
        <div className="empty-state panel">
          <h2>{running ? 'No candidates yet' : 'No candidates found'}</h2>
          <p>
            {running
              ? 'Candidates will appear here once the run saves them.'
              : 'Try adjusting the role, experience, or location criteria.'}
          </p>
        </div>
      )}
    </section>
  );
}

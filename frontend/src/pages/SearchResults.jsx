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

export default function SearchResults() {
  const { searchId } = useParams();
  const [result, setResult] = useState(null);
  const [error, setError] = useState('');

  useEffect(() => {
    let active = true;
    apiRequest(`/api/search/${encodeURIComponent(searchId)}/candidates`)
      .then((payload) => {
        if (active) setResult(payload);
      })
      .catch((requestError) => {
        if (active) setError(requestError.message);
      });
    return () => {
      active = false;
    };
  }, [searchId]);

  if (error) {
    return (
      <section className="results-page">
        <Link className="back-link" to="/">← New search</Link>
        <p className="form-error" role="alert">{error}</p>
      </section>
    );
  }
  if (!result) return <p className="loading-state">Loading candidates…</p>;

  const { criteria, candidates } = result;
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

      {candidates.length ? (
        <div className="candidate-list">
          {candidates.map((candidate) => (
            <CandidateCard key={candidate.candidate_id} candidate={candidate} />
          ))}
        </div>
      ) : (
        <div className="empty-state panel">
          <h2>No candidates found</h2>
          <p>Try adjusting the role, experience, or location criteria.</p>
        </div>
      )}
    </section>
  );
}

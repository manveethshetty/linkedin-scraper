import { useEffect, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { apiRequest, submitSearch } from '../api.js';
import { StatusBadge } from '../components.jsx';
import { locationLabel, relativeTime } from '../format.js';

function UsageStrip({ status }) {
  if (!status) return null;
  const used = Math.min(status.profiles_used_today, status.daily_limit);
  const left = status.daily_limit - used;
  return (
    <div className="usage panel" role="status">
      <div className="usage-text">
        <strong>
          Today: {used} of {status.daily_limit} LinkedIn profiles used
        </strong>
        <span>
          {left === 0
            ? 'The daily limit is reached; new searches continue tomorrow.'
            : `${left} left today. Each run visits at most ${Math.min(status.per_run_limit, left)}.`}
        </span>
      </div>
      <span className="meter" aria-hidden="true">
        <span style={{ width: `${(used / status.daily_limit) * 100}%` }} />
      </span>
      {status.verification_pending && (
        <p className="usage-warning">
          LinkedIn asked for verification on the last run. Complete it in the
          browser, then start a search here to resume scheduled searches.
        </p>
      )}
    </div>
  );
}

function RecentSearches({ searches }) {
  if (!searches?.length) return null;
  return (
    <section className="recent" aria-labelledby="recent-title">
      <h2 id="recent-title">Recent searches</h2>
      <ul className="recent-list">
        {searches.map((search) => (
          <li key={search.search_id}>
            <Link className="recent-item panel" to={`/search/${search.search_id}`}>
              <span className="recent-main">
                <strong>{search.criteria.technical_role}</strong>
                <span>{locationLabel(search.criteria.work_location)}</span>
              </span>
              <span className="recent-meta">
                <StatusBadge status={search.run?.status} />
                <span>
                  {search.candidate_count}{' '}
                  {search.candidate_count === 1 ? 'match' : 'matches'}
                  {search.last_run_at && ` · ${relativeTime(search.last_run_at)}`}
                </span>
              </span>
            </Link>
          </li>
        ))}
      </ul>
    </section>
  );
}

export default function SearchPage() {
  const navigate = useNavigate();
  const [technicalRole, setTechnicalRole] = useState('');
  const [minimumExperience, setMinimumExperience] = useState('0');
  const [workLocation, setWorkLocation] = useState('Mangaluru');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [status, setStatus] = useState(null);
  const [searches, setSearches] = useState(null);

  useEffect(() => {
    let active = true;
    // Both are optional extras: the form works without them.
    apiRequest('/api/scraper/status')
      .then((payload) => active && setStatus(payload))
      .catch(() => {});
    apiRequest('/api/searches')
      .then((payload) => active && setSearches(payload.searches))
      .catch(() => {});
    return () => {
      active = false;
    };
  }, []);

  async function handleSubmit(event) {
    event.preventDefault();
    setLoading(true);
    setError('');
    try {
      const result = await submitSearch({
        technical_role: technicalRole.trim(),
        minimum_experience: Number(minimumExperience),
        work_location: workLocation,
      });
      navigate(`/search/${result.search_id}`);
    } catch (requestError) {
      setError(requestError.message);
      setLoading(false);
    }
  }

  return (
    <div className="search-page">
      <section className="search-intro" aria-labelledby="search-title">
        <p className="eyebrow">Candidate discovery</p>
        <h1 id="search-title">Find people for a role in Mangaluru and Udupi</h1>
        <p className="page-intro">
          TalentScout reads public LinkedIn profiles at a human pace, then ranks
          each person on role fit, experience and location.
        </p>

        <form className="search-form panel" onSubmit={handleSubmit}>
          <label className="field">
            <span>Technical role</span>
            <input
              autoFocus
              required
              value={technicalRole}
              onChange={(event) => setTechnicalRole(event.target.value)}
              placeholder="e.g. Data Analyst"
              autoComplete="off"
            />
          </label>

          <div className="field-row">
            <label className="field">
              <span>Minimum experience (years)</span>
              <input
                type="number"
                inputMode="decimal"
                min="0"
                step="0.5"
                required
                value={minimumExperience}
                onChange={(event) => setMinimumExperience(event.target.value)}
              />
            </label>

            <label className="field">
              <span>Work location</span>
              <select
                value={workLocation}
                onChange={(event) => setWorkLocation(event.target.value)}
              >
                <option value="Mangaluru">Mangaluru</option>
                <option value="Udupi">Udupi</option>
                <option value="Both">Both</option>
              </select>
            </label>
          </div>

          {error && <p className="form-error" role="alert">{error}</p>}
          <button className="button button-primary" type="submit" disabled={loading}>
            {loading ? 'Starting search…' : 'Search candidates'}
          </button>
          <p className="field-help">
            A run takes from a few minutes to over half an hour. You can leave
            the results page open or come back to it later.
          </p>
        </form>
      </section>

      <aside className="search-side">
        <UsageStrip status={status} />
        <RecentSearches searches={searches} />
      </aside>
    </div>
  );
}

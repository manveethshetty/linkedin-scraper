import { useEffect, useMemo, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { apiRequest, submitSearch } from '../api.js';
import {
  ArrowRightIcon,
  BriefcaseIcon,
  MapPinIcon,
  MinusIcon,
  PlusIcon,
  SearchIcon,
  StatusBadge,
} from '../components.jsx';
import { locationLabel, plural, relativeTime } from '../format.js';

const LOCATIONS = [
  { value: 'Mangaluru', label: 'Mangaluru' },
  { value: 'Udupi', label: 'Udupi' },
  { value: 'Both', label: 'Both cities' },
];

const SUGGESTED_ROLES = ['Data Analyst', 'QA Engineer', 'Full Stack Developer', 'UI Designer'];

const STEPS = [
  {
    title: 'Discover',
    text: 'Find profiles for the role and selected location.',
  },
  {
    title: 'Enrich',
    text: 'Review experience, skills and work history.',
  },
  {
    title: 'Assess',
    text: 'Compare role fit, experience and location.',
  },
];

function UsageGauge({ status }) {
  if (!status) return null;
  const used = Math.min(status.profiles_used_today, status.daily_limit);
  const left = status.daily_limit - used;
  const share = used / status.daily_limit;
  const radius = 34;
  const circumference = 2 * Math.PI * radius;
  return (
    <section className="usage card" aria-labelledby="usage-title">
      <div className="usage-ring" aria-hidden="true">
        <svg viewBox="0 0 80 80" width="80" height="80">
          <circle className="usage-track" cx="40" cy="40" r={radius} />
          <circle
            className={`usage-arc${left === 0 ? ' usage-arc-full' : ''}`}
            cx="40"
            cy="40"
            r={radius}
            strokeDasharray={circumference}
            strokeDashoffset={circumference * (1 - share)}
          />
        </svg>
        <span>{used}</span>
      </div>
      <div className="usage-text">
        <h2 id="usage-title">Today&apos;s profile budget</h2>
        <p>
          <strong>{used}</strong> of {status.daily_limit} new profiles fetched
        </p>
        <p className="usage-sub">
          {left === 0
            ? 'Limit reached. New people are fetched again tomorrow; stored people can still be scored.'
            : `${left} left today · up to ${Math.min(status.per_run_limit, left)} per search`}
        </p>
      </div>
      {status.verification_pending && (
        <p className="usage-warning">
          The old LinkedIn scraper stopped for a verification check. Start a search here to resume
          scheduled searches.
        </p>
      )}
    </section>
  );
}

function RecentSearches({ searches, onDelete, pendingDelete, setPendingDelete, deleting, error, loadError, onRetry }) {
  return (
    <section className="recent card" id="history" aria-labelledby="recent-title">
      <div className="section-head">
        <h2 id="recent-title">Search history</h2>
        <span>{plural(searches?.length || 0, 'search', 'searches')}</span>
      </div>
      {error && <p className="form-error" role="alert">{error}</p>}
      {loadError && <div className="history-load-error" role="alert"><span>{loadError}</span><button type="button" onClick={onRetry}>Try again</button></div>}
      {searches === null && !loadError && <p className="history-empty">Loading saved searches…</p>}
      {searches?.length === 0 && <p className="history-empty">Your searches will appear here after you run one.</p>}
      <ul className="recent-list">
        {(searches || []).map((search) => (
          <li key={search.search_id}>
            <Link className="recent-item" to={`/search/${search.search_id}`}>
              <span className="recent-icon" aria-hidden="true"><BriefcaseIcon /></span>
              <span className="recent-main">
                <strong>{search.criteria.technical_role}</strong>
                <span>
                  <MapPinIcon className="icon icon-xs" /> {locationLabel(search.criteria.work_location)}
                  {search.last_run_at && ` · ${relativeTime(search.last_run_at)}`}
                </span>
              </span>
              <span className="recent-meta">
                <span className="recent-count">
                  <strong>{search.candidate_count}</strong>
                  {search.candidate_count === 1 ? 'match' : 'matches'}
                </span>
                <StatusBadge status={search.run?.status} />
              </span>
            </Link>
            {pendingDelete === search.search_id ? (
              <div className="history-confirm">
                <span>Delete this search?</span>
                <button type="button" onClick={() => onDelete(search.search_id)} disabled={deleting === search.search_id}>{deleting === search.search_id ? 'Deleting…' : 'Delete'}</button>
                <button type="button" onClick={() => setPendingDelete(null)} disabled={deleting === search.search_id}>Cancel</button>
              </div>
            ) : (
              <button type="button" className="history-remove" aria-label={`Delete ${search.criteria.technical_role} search`} title={['queued', 'running'].includes(search.run?.status) ? 'Wait for the search to finish' : `Delete ${search.criteria.technical_role} search`} disabled={['queued', 'running'].includes(search.run?.status)} onClick={() => setPendingDelete(search.search_id)}>×</button>
            )}
          </li>
        ))}
      </ul>
      <p className="history-note">Deleting a search removes its saved runs. Candidate profiles remain available for other searches.</p>
    </section>
  );
}

export default function SearchPage() {
  const navigate = useNavigate();
  const [technicalRole, setTechnicalRole] = useState('');
  const [minimumExperience, setMinimumExperience] = useState(0);
  const [workLocation, setWorkLocation] = useState('Mangaluru');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [status, setStatus] = useState(null);
  const [searches, setSearches] = useState(null);
  const [pendingDelete, setPendingDelete] = useState(null);
  const [deleting, setDeleting] = useState(null);
  const [deleteError, setDeleteError] = useState('');
  const [historyError, setHistoryError] = useState('');

  async function loadSearches() {
    setHistoryError('');
    try {
      const payload = await apiRequest('/api/searches');
      setSearches(payload.searches);
    } catch {
      setHistoryError('Could not load saved searches. Check that the backend is running.');
    }
  }

  useEffect(() => {
    let active = true;
    // Both are optional extras: the form works without them.
    apiRequest('/api/scraper/status')
      .then((payload) => active && setStatus(payload))
      .catch(() => {});
    apiRequest('/api/searches')
      .then((payload) => active && setSearches(payload.searches))
      .catch(() => active && setHistoryError('Could not load saved searches. Check that the backend is running.'));
    return () => {
      active = false;
    };
  }, []);

  // Roles searched before come first, then common ones.
  const quickRoles = useMemo(() => {
    const seen = new Map();
    for (const role of [...(searches || []).map((s) => s.criteria.technical_role), ...SUGGESTED_ROLES]) {
      const key = role.trim().toLowerCase();
      if (!seen.has(key)) seen.set(key, role.trim());
    }
    return [...seen.values()].slice(0, 6);
  }, [searches]);

  function changeYears(delta) {
    setMinimumExperience((years) => Math.max(0, Math.min(40, Math.round((Number(years) + delta) * 2) / 2)));
  }

  async function handleSubmit(event) {
    event.preventDefault();
    setLoading(true);
    setError('');
    try {
      const result = await submitSearch({
        technical_role: technicalRole.trim(),
        minimum_experience: Number(minimumExperience) || 0,
        work_location: workLocation,
      });
      navigate(`/search/${result.search_id}`);
    } catch (requestError) {
      setError(requestError.message);
      setLoading(false);
    }
  }

  async function handleDelete(searchId) {
    setDeleting(searchId);
    setDeleteError('');
    try {
      await apiRequest(`/api/searches/${searchId}`, { method: 'DELETE' });
      setSearches((current) => current.filter((search) => search.search_id !== searchId));
      setPendingDelete(null);
    } catch (requestError) {
      setDeleteError(requestError.message);
    } finally {
      setDeleting(null);
    }
  }

  return (
    <div className="search-page">
      <div className="dashboard-heading"><div><p className="section-kicker">TALENT DISCOVERY</p><h1>Find candidates</h1><p>Search and review technical talent in Mangaluru and Udupi.</p></div><span>Recruiting workspace</span></div>
      <section className="hero" aria-labelledby="search-title">
        <div className="hero-copy">
          <p className="section-kicker">START HERE</p>
          <h2 id="search-title">New search</h2>
          <p className="hero-intro">Choose a role and location. We&apos;ll find profiles and rank candidates by fit.</p>
        </div>

        <form className="search-card" onSubmit={handleSubmit} aria-label="New candidate search">
          <label className="field">
            <span className="field-label">Role to hire</span>
            <span className="input-icon">
              <SearchIcon />
              <input
                autoFocus
                required
                value={technicalRole}
                onChange={(event) => setTechnicalRole(event.target.value)}
                placeholder="e.g. Data Analyst"
                autoComplete="off"
              />
            </span>
          </label>
          <div className="quick-roles" role="group" aria-label="Quick picks">
            {quickRoles.map((role) => (
              <button
                type="button"
                key={role}
                className={`quick-role${technicalRole.trim().toLowerCase() === role.toLowerCase() ? ' is-active' : ''}`}
                onClick={() => setTechnicalRole(role)}
              >
                {role}
              </button>
            ))}
          </div>

          <fieldset className="field">
            <legend className="field-label">Work location</legend>
            <div className="segmented">
              {LOCATIONS.map((option) => (
                <label key={option.value} className="segment">
                  <input
                    type="radio"
                    name="work_location"
                    value={option.value}
                    checked={workLocation === option.value}
                    onChange={() => setWorkLocation(option.value)}
                  />
                  <span><MapPinIcon className="icon icon-xs" /> {option.label}</span>
                </label>
              ))}
            </div>
          </fieldset>

          <div className="field">
            <label className="field-label" htmlFor="min-years">Minimum experience</label>
            <div className="stepper">
              <button type="button" onClick={() => changeYears(-0.5)} aria-label="Half a year less" disabled={Number(minimumExperience) <= 0}>
                <MinusIcon />
              </button>
              <span className="stepper-value">
                <input
                  id="min-years"
                  type="number"
                  inputMode="decimal"
                  min="0"
                  max="40"
                  step="0.5"
                  required
                  value={minimumExperience}
                  onChange={(event) => setMinimumExperience(event.target.value)}
                />
                <span>years</span>
              </span>
              <button type="button" onClick={() => changeYears(0.5)} aria-label="Half a year more">
                <PlusIcon />
              </button>
            </div>
            <p className="field-help">You can adjust this when reviewing results.</p>
          </div>

          {error && <p className="form-error" role="alert">{error}</p>}
          <button className="button button-primary button-lg" type="submit" disabled={loading}>
            {loading ? <><span className="spinner" aria-hidden="true" /> Starting search…</> : <>Find candidates <ArrowRightIcon /></>}
          </button>
        </form>
      </section>

      <section className="how" aria-label="How a search works">
        {STEPS.map(({ title, text }, index) => (
          <article className="how-step" key={title}>
            <span className="how-icon" aria-hidden="true">0{index + 1}</span>
            <div>
              <h2>{title}</h2>
              <p>{text}</p>
            </div>
          </article>
        ))}
      </section>

      <div className="search-lower">
        <RecentSearches searches={searches} onDelete={handleDelete} pendingDelete={pendingDelete} setPendingDelete={setPendingDelete} deleting={deleting} error={deleteError} loadError={historyError} onRetry={loadSearches} />
        <aside>
          <UsageGauge status={status} />
        </aside>
      </div>
    </div>
  );
}

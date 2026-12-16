import { useEffect, useMemo, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { apiRequest, submitSearch } from '../api.js';
import {
  ArrowRightIcon,
  BriefcaseIcon,
  ClockIcon,
  LayersIcon,
  MapPinIcon,
  MinusIcon,
  PlusIcon,
  RadarIcon,
  SearchIcon,
  ShieldIcon,
  SparklesIcon,
  StatusBadge,
} from '../components.jsx';
import { locationLabel, plural, relativeTime } from '../format.js';

const LOCATIONS = [
  { value: 'Mangaluru', label: 'Mangaluru' },
  { value: 'Udupi', label: 'Udupi' },
  { value: 'Both', label: 'Both cities' },
];

const SUGGESTED_ROLES = ['Data Analyst', 'QA Engineer', 'Full Stack Developer', 'AI Engineer', 'UI Designer'];

const STEPS = [
  {
    icon: RadarIcon,
    title: 'Discover',
    text: 'Searches public LinkedIn profiles for the role and city through a data API. No LinkedIn login is used.',
  },
  {
    icon: LayersIcon,
    title: 'Enrich',
    text: 'Fetches full profiles (jobs, skills, About) for new people only. People already on file are re-scored for free.',
  },
  {
    icon: SparklesIcon,
    title: 'Assess',
    text: 'Gemini reads each profile and scores role fit; experience and location complete the match score.',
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

function RecentSearches({ searches }) {
  if (!searches?.length) return null;
  return (
    <section className="recent" aria-labelledby="recent-title">
      <div className="section-head">
        <h2 id="recent-title">Recent searches</h2>
        <span>{plural(searches.length, 'search', 'searches')}</span>
      </div>
      <ul className="recent-list">
        {searches.map((search) => (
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
              <ArrowRightIcon className="icon recent-arrow" />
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
  const [minimumExperience, setMinimumExperience] = useState(0);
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

  return (
    <div className="search-page">
      <section className="hero" aria-labelledby="search-title">
        <div className="hero-glow" aria-hidden="true" />
        <div className="hero-copy">
          <p className="eyebrow eyebrow-on-dark">
            <SparklesIcon className="icon icon-xs" /> AI talent discovery · Mangaluru &amp; Udupi
          </p>
          <h1 id="search-title">
            Find the right people, <span className="text-gradient">ranked by fit.</span>
          </h1>
          <p className="hero-intro">
            Name a role. TalentScout finds matching professionals on LinkedIn, reads their full
            profiles and has Gemini score every one for role fit, experience and location.
          </p>
          <ul className="hero-points">
            <li><ClockIcon className="icon icon-sm" /> Most searches finish in 1–3 minutes</li>
            <li><ShieldIcon className="icon icon-sm" /> No LinkedIn account or login involved</li>
          </ul>
        </div>

        <form className="search-card" onSubmit={handleSubmit} aria-label="New candidate search">
          <label className="field">
            <span className="field-label">Role</span>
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
            <legend className="field-label">Location</legend>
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
            <p className="field-help">Used to rank results; you can change it later without a new search.</p>
          </div>

          {error && <p className="form-error" role="alert">{error}</p>}
          <button className="button button-primary button-lg" type="submit" disabled={loading}>
            {loading ? <><span className="spinner" aria-hidden="true" /> Starting search…</> : <>Find candidates <ArrowRightIcon /></>}
          </button>
        </form>
      </section>

      <section className="how" aria-label="How a search works">
        {STEPS.map(({ icon: StepIcon, title, text }, index) => (
          <article className="how-step" key={title}>
            <span className="how-icon" aria-hidden="true"><StepIcon /></span>
            <div>
              <h2><span className="how-number">0{index + 1}</span> {title}</h2>
              <p>{text}</p>
            </div>
          </article>
        ))}
      </section>

      <div className="search-lower">
        <RecentSearches searches={searches} />
        <aside>
          <UsageGauge status={status} />
        </aside>
      </div>
    </div>
  );
}

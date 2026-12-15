import { useEffect, useMemo, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { apiRequest, submitSearch } from '../api.js';
import {
  ArrowLeftIcon,
  RefreshIcon,
  ScoreBreakdown,
  ScoreTile,
  SkillChips,
  StatusBadge,
} from '../components.jsx';
import {
  ACTIVE_STATUSES,
  formatYears,
  initials,
  locationLabel,
  relativeTime,
  rescore,
} from '../format.js';

const POLL_INTERVAL_MS = 5000;
// Only the best are listed at first; "Show more" adds this many at a time.
const RESULTS_PAGE = 100;

function CandidateCard({ candidate, searchId, years, minRoleFit }) {
  return (
    <li>
      <Link
        className="candidate-card panel"
        to={`/candidates/${candidate.candidate_id}?search=${searchId}&years=${years}`}
      >
        <div className="card-person">
          <span className="avatar" aria-hidden="true">{initials(candidate.name)}</span>
          <div className="card-heading">
            <h2>{candidate.name}</h2>
            <p className="card-role">
              {candidate.current_role || candidate.headline || 'Role not stated'}
              {candidate.current_company && <span> · {candidate.current_company}</span>}
            </p>
            <p className="card-facts">
              <span>{candidate.work_location || 'Location not stated'}</span>
              <span>{formatYears(candidate.total_experience_years)}</span>
            </p>
            {candidate.role_match < minRoleFit && (
              <p className="low-fit-tag">Below role fit {minRoleFit}</p>
            )}
            <SkillChips skills={candidate.skills} limit={5} />
          </div>
        </div>
        <div className="card-score">
          <ScoreTile score={candidate.final_score} label={candidate.recommendation} />
          <ScoreBreakdown candidate={candidate} compact />
        </div>
      </Link>
    </li>
  );
}

function RunStatus({ run }) {
  if (!run || run.status === 'completed') return null;

  if (run.waiting_for === 'captcha') {
    return (
      <div className="notice notice-warning" role="alert">
        <h2>LinkedIn wants a CAPTCHA solved</h2>
        <p>
          On the computer running TalentScout, a Chromium window opened by the
          scraper is showing LinkedIn&apos;s check (look for it in the taskbar).
          Solve it there and this search carries on by itself.
        </p>
        <p>
          If nobody solves it within {run.captcha_wait_minutes ?? 5} minutes, the
          run stops and this page explains how to continue.
        </p>
      </div>
    );
  }

  if (ACTIVE_STATUSES.includes(run.status)) {
    return (
      <div className="notice notice-info" role="status">
        <h2>{run.status === 'queued' ? 'Search queued' : 'Search in progress'}</h2>
        <p>
          Profiles are visited at a human pace, so a run can take from a few
          minutes to over half an hour. This page updates by itself; you can
          leave it and come back.
        </p>
        {run.message && <p className="notice-log">{run.message}</p>}
      </div>
    );
  }

  if (run.status === 'verification_required') {
    return (
      <div className="notice notice-warning" role="alert">
        <h2>LinkedIn needs manual verification</h2>
        <p>{run.message}</p>
        <p>
          Ask whoever looks after the TalentScout computer to do this, then click
          Run again.
        </p>
        <p>Scheduled daily searches are paused until a search is started from here again.</p>
      </div>
    );
  }

  return (
    <div className="notice notice-error" role="alert">
      <h2>The last run did not finish</h2>
      <p>{run.message || 'Unknown error.'}</p>
      <p>Candidates saved before it stopped are kept; run the search again to continue.</p>
    </div>
  );
}

function Toggle({ checked, onChange, children }) {
  return (
    <label className="toggle">
      <input type="checkbox" checked={checked} onChange={(event) => onChange(event.target.checked)} />
      <span className="toggle-track" aria-hidden="true" />
      <span>{children}</span>
    </label>
  );
}

export default function SearchResults() {
  const { searchId } = useParams();
  const [result, setResult] = useState(null);
  const [error, setError] = useState('');
  const [reloadKey, setReloadKey] = useState(0);
  const [starting, setStarting] = useState(false);
  const [onlyLocation, setOnlyLocation] = useState(true);
  const [onlyExperienced, setOnlyExperienced] = useState(false);
  // Experience is a filter, not part of the saved search: changing it
  // re-ranks here and never starts a run.
  const [minYears, setMinYears] = useState('');
  const [sortBy, setSortBy] = useState('score');
  // People below the role-fit cutoff are stored but left out unless asked for.
  const [showHidden, setShowHidden] = useState(false);
  const [visibleCount, setVisibleCount] = useState(RESULTS_PAGE);

  useEffect(() => {
    setMinYears('');  // a different search starts from its own default
  }, [searchId]);

  useEffect(() => {
    let active = true;
    let timer = null;

    function load() {
      const query = showHidden ? '?include_hidden=1' : '';
      apiRequest(`/api/search/${encodeURIComponent(searchId)}/candidates${query}`)
        .then((payload) => {
          if (!active) return;
          setResult(payload);
          setMinYears((current) =>
            current === '' ? String(payload.criteria.minimum_experience) : current,
          );
          setError('');
          if (payload.run && ACTIVE_STATUSES.includes(payload.run.status)) {
            timer = setTimeout(load, POLL_INTERVAL_MS);
          }
        })
        .catch((requestError) => {
          if (!active) return;
          setError(requestError.message);
          // Keep polling through brief backend restarts (network errors and
          // 5xx), but not when the search does not exist.
          if (!requestError.status || requestError.status >= 500) {
            timer = setTimeout(load, POLL_INTERVAL_MS * 2);
          }
        });
    }

    load();
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [searchId, reloadKey, showHidden]);

  const candidates = result?.candidates || [];
  const years = Number(minYears) >= 0 ? Number(minYears) : 0;
  const shown = useMemo(() => {
    const list = candidates.map((candidate) => rescore(candidate, years)).filter(
      (candidate) =>
        (!onlyLocation || candidate.location_match === 100) &&
        (!onlyExperienced || candidate.experience_match === 100),
    );
    list.sort((a, b) => b.final_score - a.final_score || b.role_match - a.role_match);
    if (sortBy === 'experience') {
      list.sort(
        (a, b) => (b.total_experience_years ?? -1) - (a.total_experience_years ?? -1),
      );
    }
    return list;
  }, [candidates, onlyLocation, onlyExperienced, sortBy, years]);

  useEffect(() => {
    setVisibleCount(RESULTS_PAGE);  // new filters start again from the top
  }, [searchId, onlyLocation, onlyExperienced, sortBy, years, showHidden]);

  async function runAgain() {
    setStarting(true);
    setError('');
    try {
      await submitSearch({ ...result.criteria, minimum_experience: years });
      setReloadKey((key) => key + 1);
    } catch (requestError) {
      setError(requestError.message);
    } finally {
      setStarting(false);
    }
  }

  if (error && !result) {
    return (
      <section className="results-page">
        <Link className="back-link" to="/"><ArrowLeftIcon /> New search</Link>
        <p className="form-error" role="alert">{error}</p>
      </section>
    );
  }
  if (!result) return <p className="loading-state" role="status">Loading candidates…</p>;

  const { criteria, run } = result;
  const running = run && ACTIVE_STATUSES.includes(run.status);
  const filteredOut = candidates.length - shown.length;
  const lowFitCount = result.hidden_count ?? 0;
  const minRoleFit = result.min_role_fit ?? 0;
  const listed = shown.slice(0, visibleCount);
  const lastRun = run?.finished_at || run?.started_at;

  return (
    <section className="results-page" aria-labelledby="results-title">
      <Link className="back-link" to="/"><ArrowLeftIcon /> New search</Link>

      <header className="results-header">
        <div>
          <p className="eyebrow">Search results</p>
          <h1 id="results-title">{criteria.technical_role}</h1>
          <p className="results-criteria">
            <span>{locationLabel(criteria.work_location)}</span>
            <StatusBadge status={run?.status} />
            {lastRun && !running && <span>Last run {relativeTime(lastRun)}</span>}
          </p>
        </div>
        <button
          className="button button-secondary"
          type="button"
          onClick={runAgain}
          disabled={running || starting}
        >
          <RefreshIcon />
          {running ? 'Run in progress' : starting ? 'Starting…' : 'Run again'}
        </button>
      </header>

      {error && <p className="form-error" role="alert">{error}</p>}
      <RunStatus run={run} />

      {(candidates.length > 0 || lowFitCount > 0) && (
        <div className="toolbar" role="group" aria-label="Filter and sort">
          <Toggle checked={onlyLocation} onChange={setOnlyLocation}>
            Only in {locationLabel(criteria.work_location)}
          </Toggle>
          <label className="years-field">
            <span>Minimum years</span>
            <input
              type="number"
              inputMode="decimal"
              min="0"
              step="0.5"
              value={minYears}
              onChange={(event) => setMinYears(event.target.value)}
            />
          </label>
          <Toggle checked={onlyExperienced} onChange={setOnlyExperienced}>
            Only {years}+ years
          </Toggle>
          <label className="sort">
            <span>Sort by</span>
            <select value={sortBy} onChange={(event) => setSortBy(event.target.value)}>
              <option value="score">Match score</option>
              <option value="experience">Experience</option>
            </select>
          </label>
          {lowFitCount > 0 && (
            <Toggle checked={showHidden} onChange={setShowHidden}>
              Show hidden
            </Toggle>
          )}
          <p className="toolbar-count" aria-live="polite">
            {shown.length > listed.length ? 'Showing top' : 'Showing'} {listed.length} of{' '}
            {shown.length}
            {!showHidden && lowFitCount > 0 &&
              ` · ${lowFitCount} below role fit ${minRoleFit} hidden`}
          </p>
        </div>
      )}

      {listed.length ? (
        <>
          <ol className="candidate-list">
            {listed.map((candidate) => (
              <CandidateCard
                key={candidate.candidate_id}
                candidate={candidate}
                searchId={searchId}
                years={years}
                minRoleFit={minRoleFit}
              />
            ))}
          </ol>
          {shown.length > listed.length && (
            <button
              className="button button-secondary show-more"
              type="button"
              onClick={() => setVisibleCount((count) => count + RESULTS_PAGE)}
            >
              Show {Math.min(RESULTS_PAGE, shown.length - listed.length)} more
            </button>
          )}
        </>
      ) : (
        <div className="empty-state panel">
          <h2>
            {filteredOut > 0
              ? 'No candidates match these filters'
              : lowFitCount > 0
                ? `No one at role fit ${minRoleFit} or above yet`
                : running
                ? 'No candidates yet'
                : 'No candidates found'}
          </h2>
          <p>
            {filteredOut > 0
              ? `${filteredOut} scored ${filteredOut === 1 ? 'person is' : 'people are'} hidden. Turn off a filter to see them.`
              : lowFitCount > 0
                ? `${lowFitCount} scored ${lowFitCount === 1 ? 'person is' : 'people are'} below role fit ${minRoleFit}. Turn on "Show hidden" to see them.`
                : running
                ? 'Candidates appear here as soon as their profiles are read and scored.'
                : 'Try a broader role name or the other location.'}
          </p>
        </div>
      )}
    </section>
  );
}

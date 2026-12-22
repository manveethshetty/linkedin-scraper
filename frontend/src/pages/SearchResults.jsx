import { useEffect, useMemo, useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { apiRequest, submitSearch } from '../api.js';
import {
  ArrowLeftIcon,
  Avatar,
  CandidateFlags,
  EmptyState,
  ErrorState,
  RefreshIcon,
  ScoreBar,
  SkeletonRows,
  shouldOpenRow,
  Toggle,
  StatusBadge,
} from '../components.jsx';
import RunTracker, { RunProblem } from '../RunTracker.jsx';
import {
  ACTIVE_STATUSES,
  estimateFetchCost,
  formatUsd,
  formatYears,
  initials,
  lastProfileCount,
  locationLabel,
  MAX_PROFILES_TO_FETCH,
  parseProfileCount,
  relativeTime,
  rememberProfileCount,
  rescore,
  searchLabel,
} from '../format.js';
import { useWorkspace } from '../workspace.jsx';

const POLL_INTERVAL_MS = 3000;
// Only the best are listed at first; "Show more" adds this many at a time.
const RESULTS_PAGE = 100;

function ResultRow({ candidate, rank, href, minRoleFit }) {
  const navigate = useNavigate();
  const belowFit = candidate.role_match < minRoleFit;
  return (
    <tr
      className={`is-clickable${candidate.rejected ? ' is-rejected' : ''}`}
      onClick={(event) => {
        if (shouldOpenRow(event)) navigate(href);
      }}
    >
      <td className="col-rank">{rank}</td>
      <td className="cell-main">
        <div className="cell-person">
          <Avatar initials={initials(candidate.name)} />
          <div className="person-text">
            <Link className="person-name" to={href}>
              <span className="visually-hidden">Rank {rank}: </span>{candidate.name}
            </Link>
            <span className="person-title">
              {candidate.current_role || candidate.headline || 'Role not stated'}
              {candidate.current_company && ` at ${candidate.current_company}`}
            </span>
            {belowFit && (
              <ul className="flags"><li className="flag flag-warn">Below role fit {minRoleFit}</li></ul>
            )}
            <CandidateFlags candidate={{ ...candidate, tags: [] }} />
          </div>
        </div>
      </td>
      <td data-label="Experience" className="num">{formatYears(candidate.total_experience_years)}</td>
      <td data-label="Location">{candidate.work_location || <span className="muted">Not stated</span>}</td>
      <td data-label="Role fit" className="col-num num">{candidate.role_match}</td>
      <td data-label="Overall match" className="col-score">
        <ScoreBar
          score={candidate.final_score}
          caption={candidate.recommendation}
          label={`Overall match ${candidate.final_score} of 100`}
        />
      </td>
    </tr>
  );
}

function Metrics({ shown }) {
  if (!shown.length) return null;
  const top = shown.reduce((best, c) => Math.max(best, c.final_score ?? 0), 0);
  const strong = shown.filter((c) => c.final_score >= 80).length;
  const average = Math.round(shown.reduce((sum, c) => sum + (c.final_score ?? 0), 0) / shown.length);
  const items = [
    ['Candidates', shown.length],
    ['Highly recommended', strong],
    ['Top overall match', top],
    ['Average overall match', average],
  ];
  return (
    <dl className="panel metrics-row">
      {items.map(([label, value]) => (
        <div className="metric" key={label}>
          <dt className="metric-label">{label}</dt>
          <dd className="metric-value">{value}</dd>
        </div>
      ))}
    </dl>
  );
}

/** "Run again" with the number of profiles to fetch, prefilled from the last run. */
function RunAgain({ run, criteria, minimumYears, disabled, onStarted }) {
  const [profiles, setProfiles] = useState(() => String(run?.profiles_to_fetch || lastProfileCount() || ''));
  const [fieldError, setFieldError] = useState('');
  const [starting, setStarting] = useState(false);
  const count = parseProfileCount(profiles);
  const cost = estimateFetchCost(count, criteria.work_location);

  useEffect(() => {
    if (run?.profiles_to_fetch) setProfiles((current) => current || String(run.profiles_to_fetch));
  }, [run?.profiles_to_fetch]);

  async function start(event) {
    event.preventDefault();
    if (!String(profiles).trim()) {
      setFieldError('Please enter how many profiles to fetch.');
      return;
    }
    if (count === null) {
      setFieldError(`Enter a whole number from 1 to ${MAX_PROFILES_TO_FETCH}.`);
      return;
    }
    setFieldError('');
    setStarting(true);
    try {
      await submitSearch({ ...criteria, minimum_experience: minimumYears, profiles_to_fetch: count });
      rememberProfileCount(count);
      onStarted();
    } catch (requestError) {
      setFieldError(requestError.message);
    } finally {
      setStarting(false);
    }
  }

  return (
    <form className="run-again" onSubmit={start} noValidate>
      <div className="field">
        <label className="field-label" htmlFor="run-again-profiles">Profiles to fetch</label>
        <input
          id="run-again-profiles"
          className="input input-number"
          type="number"
          inputMode="numeric"
          min="1"
          max={MAX_PROFILES_TO_FETCH}
          placeholder="e.g. 50"
          value={profiles}
          onChange={(event) => setProfiles(event.target.value)}
          aria-invalid={Boolean(fieldError)}
          aria-describedby="run-again-help"
          disabled={disabled}
        />
      </div>
      <button className="button button-primary" type="submit" disabled={disabled || starting}>
        <RefreshIcon className={`icon icon-sm${disabled || starting ? ' spin' : ''}`} />
        {disabled ? 'Search running' : starting ? 'Starting…' : 'Run again'}
      </button>
      <p id="run-again-help" className={fieldError ? 'field-error' : 'field-help'} role={fieldError ? 'alert' : undefined}>
        {fieldError || (cost != null && !disabled ? `Est. Apify cost up to ${formatUsd(cost)}` : '')}
      </p>
    </form>
  );
}

export default function SearchResults() {
  const { searchId } = useParams();
  const { refresh } = useWorkspace();
  const [result, setResult] = useState(null);
  const [error, setError] = useState('');
  const [reloadKey, setReloadKey] = useState(0);
  const [onlyLocation, setOnlyLocation] = useState(true);
  const [onlyExperienced, setOnlyExperienced] = useState(false);
  // Experience is a filter, not part of the saved search: changing it
  // re-ranks here and never starts a run.
  const [minYears, setMinYears] = useState('');
  const [sortBy, setSortBy] = useState('score');
  // People below the role-fit cutoff are stored but left out unless asked for.
  const [showHidden, setShowHidden] = useState(false);
  // Rejected people stay stored but are left out unless asked for.
  const [showRejected, setShowRejected] = useState(false);
  const [visibleCount, setVisibleCount] = useState(RESULTS_PAGE);

  useEffect(() => {
    setMinYears('');  // a different search starts from its own default
    setResult(null);
  }, [searchId]);

  useEffect(() => {
    let active = true;
    let timer = null;

    function load() {
      const flags = new URLSearchParams();
      if (showHidden) flags.set('include_hidden', '1');
      if (showRejected) flags.set('include_rejected', '1');
      const query = flags.toString() ? `?${flags}` : '';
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
  }, [searchId, reloadKey, showHidden, showRejected]);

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
    } else if (sortBy === 'role') {
      list.sort((a, b) => b.role_match - a.role_match || b.final_score - a.final_score);
    }
    return list;
  }, [candidates, onlyLocation, onlyExperienced, sortBy, years]);

  useEffect(() => {
    setVisibleCount(RESULTS_PAGE);  // new filters start again from the top
  }, [searchId, onlyLocation, onlyExperienced, sortBy, years, showHidden, showRejected]);

  const back = <Link className="back-link" to="/"><ArrowLeftIcon className="icon icon-sm" /> Search</Link>;

  if (error && !result) {
    return (
      <section>
        {back}
        <ErrorState message={`Could not load this search. ${error}`} onRetry={() => setReloadKey((key) => key + 1)} />
      </section>
    );
  }
  if (!result) {
    return (
      <section aria-busy="true">
        <p className="visually-hidden" role="status">Loading candidates…</p>
        {back}
        <span className="skeleton" style={{ width: 240, height: 28, marginBottom: 24 }} />
        <div className="panel"><SkeletonRows rows={6} columns={5} /></div>
      </section>
    );
  }

  const { criteria, run } = result;
  const running = run && ACTIVE_STATUSES.includes(run.status);
  const filteredOut = candidates.length - shown.length;
  const lowFitCount = result.hidden_count ?? 0;
  const rejectedCount = result.rejected_count ?? 0;
  const minRoleFit = result.min_role_fit ?? 0;
  const listed = shown.slice(0, visibleCount);
  const lastRun = run?.finished_at || run?.started_at;
  const hasAnyone = candidates.length > 0 || lowFitCount > 0 || rejectedCount > 0;

  let table;
  if (listed.length) {
    table = (
      <>
        <div className="table-wrap">
          <table className="data-table stack-table">
            <thead>
              <tr>
                <th scope="col" className="col-rank">#</th>
                <th scope="col">Candidate</th>
                <th scope="col">Experience</th>
                <th scope="col">Location</th>
                <th scope="col" className="col-num" title="How well the person fits the role alone">Role fit</th>
                <th scope="col" className="col-score" title="Role fit 50%, experience 35%, location 15%">Overall match</th>
              </tr>
            </thead>
            <tbody>
              {listed.map((candidate, index) => (
                <ResultRow
                  key={candidate.candidate_id}
                  candidate={candidate}
                  rank={index + 1}
                  minRoleFit={minRoleFit}
                  href={`/candidates/${candidate.candidate_id}?search=${searchId}&years=${years}`}
                />
              ))}
            </tbody>
          </table>
        </div>
        {shown.length > listed.length && (
          <div className="table-foot">
            <span>Showing top {listed.length} of {shown.length}</span>
            <button
              className="button button-secondary button-sm"
              type="button"
              onClick={() => setVisibleCount((count) => count + RESULTS_PAGE)}
            >
              Show {Math.min(RESULTS_PAGE, shown.length - listed.length)} more
            </button>
          </div>
        )}
      </>
    );
  } else if (running && !candidates.length) {
    table = <SkeletonRows rows={4} columns={5} />;
  } else {
    table = (
      <EmptyState
        title={filteredOut > 0
          ? 'No candidates match these filters'
          : lowFitCount > 0
            ? `No one at role fit ${minRoleFit} or above yet`
            : 'No candidates found'}
        action={lowFitCount > 0 && !showHidden && filteredOut === 0 && (
          <button className="button button-secondary" type="button" onClick={() => setShowHidden(true)}>
            Show {lowFitCount} below role fit {minRoleFit}
          </button>
        )}
      >
        {filteredOut > 0
          ? `${filteredOut} scored ${filteredOut === 1 ? 'person is' : 'people are'} hidden by the filters. Turn one off to see them.`
          : lowFitCount > 0
            ? `${lowFitCount} scored ${lowFitCount === 1 ? 'person is' : 'people are'} below role fit ${minRoleFit}. Run the search again to fetch more people, or show the hidden ones.`
            : running ? 'The search is still running.' : 'Try a broader role name or the other city.'}
      </EmptyState>
    );
  }

  return (
    <section aria-labelledby="results-title">
      {back}

      <header className="page-header">
        <div>
          <div className="title-row">
            <h1 id="results-title">{criteria.technical_role}</h1>
            <StatusBadge status={run?.status} />
          </div>
          <p className="results-meta">
            <span>{locationLabel(criteria.work_location)}</span>
            {lastRun && !running && run?.status !== 'failed' && <span>Last run {relativeTime(lastRun)}</span>}
            {run?.profiles_to_fetch && <span>{run.profiles_to_fetch} profiles requested</span>}
          </p>
          {criteria.search_titles?.length > 1 && (
            <p className="results-titles">Also searched: {criteria.search_titles.slice(1).join(', ')}</p>
          )}
        </div>
        <RunAgain
          run={run}
          criteria={criteria}
          minimumYears={years}
          disabled={running}
          onStarted={() => {
            setReloadKey((key) => key + 1);
            refresh();
          }}
        />
      </header>

      {error && <ErrorState message={`Lost contact with the server. Retrying… ${error}`} />}
      <RunTracker run={run} criteria={criteria} />
      <RunProblem run={run} />

      {hasAnyone && <Metrics shown={shown} />}

      <div className="panel section-gap">
        {hasAnyone && (
          <>
            <div className="toolbar" role="group" aria-label="Filter and sort">
              <div className="toolbar-filters">
                <Toggle checked={onlyLocation} onChange={setOnlyLocation}>
                  Only {locationLabel(criteria.work_location)}
                </Toggle>
                <label className="inline-field">
                  <span>Min. years</span>
                  <input
                    className="input input-number"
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
                {lowFitCount > 0 && (
                  <Toggle checked={showHidden} onChange={setShowHidden}>
                    Show {lowFitCount} below role fit {minRoleFit}
                  </Toggle>
                )}
                {(rejectedCount > 0 || showRejected) && (
                  <Toggle checked={showRejected} onChange={setShowRejected}>
                    Show {rejectedCount} rejected
                  </Toggle>
                )}
              </div>
              <label className="inline-field">
                <span>Sort</span>
                <select className="select" value={sortBy} onChange={(event) => setSortBy(event.target.value)}>
                  <option value="score">Overall match</option>
                  <option value="role">Role fit</option>
                  <option value="experience">Experience</option>
                </select>
              </label>
            </div>
            <p className="toolbar-count" aria-live="polite">
              Overall match is for {searchLabel(criteria, years)}.
              {' '}{shown.length} listed
              {!showHidden && lowFitCount > 0 && ` · ${lowFitCount} below role fit ${minRoleFit} hidden`}
              {!showRejected && rejectedCount > 0 && ` · ${rejectedCount} rejected hidden`}
            </p>
          </>
        )}
        {table}
      </div>
    </section>
  );
}

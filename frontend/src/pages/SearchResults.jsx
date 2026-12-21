import { useEffect, useMemo, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { apiRequest, submitSearch } from '../api.js';
import {
  ArrowLeftIcon,
  ArrowRightIcon,
  Avatar,
  BriefcaseIcon,
  BuildingIcon,
  MapPinIcon,
  RecommendationTag,
  RefreshIcon,
  ScoreBreakdown,
  ScoreRing,
  SkillChips,
  StatusBadge,
  Toggle,
  UsersIcon,
} from '../components.jsx';
import RunTracker, { RunProblem } from '../RunTracker.jsx';
import {
  ACTIVE_STATUSES,
  formatYears,
  initials,
  locationLabel,
  relativeTime,
  rescore,
} from '../format.js';

const POLL_INTERVAL_MS = 3000;
// Only the best are listed at first; "Show more" adds this many at a time.
const RESULTS_PAGE = 100;

function CandidateCard({ candidate, rank, searchId, years, minRoleFit, index }) {
  return (
    <li className="candidate-item" style={{ '--stagger': Math.min(index, 12) }}>
      <Link
        className="candidate-card"
        to={`/candidates/${candidate.candidate_id}?search=${searchId}&years=${years}`}
      >
        <span className="rank" aria-label={`Rank ${rank}`}>{rank}</span>
        <div className="card-person">
          <Avatar name={candidate.name} initials={initials(candidate.name)} />
          <div className="card-heading">
            <div className="card-title">
              <h2>{candidate.name}</h2>
              <RecommendationTag score={candidate.final_score}>{candidate.recommendation}</RecommendationTag>
              {candidate.role_match < minRoleFit && (
                <span className="low-fit-tag">Below role fit {minRoleFit}</span>
              )}
              {candidate.rejected && <span className="flag flag-rejected">Rejected</span>}
            </div>
            <p className="card-role">
              <BriefcaseIcon className="icon icon-sm" />
              <span>
                {candidate.current_role || candidate.headline || 'Role not stated'}
                {candidate.current_company && <span className="muted"> at {candidate.current_company}</span>}
              </span>
            </p>
            <p className="card-facts">
              <span><MapPinIcon className="icon icon-xs" /> {candidate.work_location || 'Location not stated'}</span>
              <span><BuildingIcon className="icon icon-xs" /> {formatYears(candidate.total_experience_years)}</span>
            </p>
            <SkillChips skills={candidate.skills} limit={5} />
          </div>
        </div>
        <div className="card-score">
          <ScoreRing score={candidate.final_score} size={76} stroke={7} caption="match" label={`Match score ${candidate.final_score} of 100`} />
          <ScoreBreakdown candidate={candidate} compact />
        </div>
        <ArrowRightIcon className="icon card-arrow" />
      </Link>
    </li>
  );
}

function StatsStrip({ shown }) {
  if (!shown.length) return null;
  const top = shown.reduce((best, c) => Math.max(best, c.final_score ?? 0), 0);
  const strong = shown.filter((c) => c.final_score >= 80).length;
  const average = Math.round(shown.reduce((sum, c) => sum + (c.final_score ?? 0), 0) / shown.length);
  const items = [
    ['Candidates', shown.length, 'match the filters'],
    ['Highly recommended', strong, 'score 80 or more'],
    ['Top score', top, 'out of 100'],
    ['Average score', average, 'across this list'],
  ];
  return (
    <dl className="stats-strip">
      {items.map(([label, value, note]) => (
        <div className="stat" key={label}>
          <dt>{label}</dt>
          <dd>
            <strong>{value}</strong>
            <span>{note}</span>
          </dd>
        </div>
      ))}
    </dl>
  );
}

function SkeletonList() {
  return (
    <ol className="candidate-list" aria-hidden="true">
      {[0, 1, 2].map((key) => (
        <li key={key} className="skeleton-card">
          <span className="skeleton skeleton-avatar" />
          <span className="skeleton-lines">
            <span className="skeleton skeleton-line" style={{ width: '38%' }} />
            <span className="skeleton skeleton-line" style={{ width: '62%' }} />
            <span className="skeleton skeleton-line" style={{ width: '48%' }} />
          </span>
          <span className="skeleton skeleton-ring" />
        </li>
      ))}
    </ol>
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
  // Rejected people stay stored but are left out unless asked for.
  const [showRejected, setShowRejected] = useState(false);
  const [visibleCount, setVisibleCount] = useState(RESULTS_PAGE);

  useEffect(() => {
    setMinYears('');  // a different search starts from its own default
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
  if (!result) {
    return (
      <section className="results-page" aria-busy="true">
        <p className="visually-hidden" role="status">Loading candidates…</p>
        <span className="skeleton skeleton-title" />
        <SkeletonList />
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

  return (
    <section className="results-page" aria-labelledby="results-title">
      <Link className="back-link" to="/"><ArrowLeftIcon /> New search</Link>

      <header className="results-header">
        <div>
          <p className="eyebrow">Search results</p>
          <h1 id="results-title">{criteria.technical_role}</h1>
          <p className="results-criteria">
            <span className="criteria-chip"><MapPinIcon className="icon icon-xs" /> {locationLabel(criteria.work_location)}</span>
            <StatusBadge status={run?.status} />
            {lastRun && !running && <span className="muted">Last run {relativeTime(lastRun)}</span>}
          </p>
        </div>
        <button
          className="button button-secondary"
          type="button"
          onClick={runAgain}
          disabled={running || starting}
        >
          <RefreshIcon className={`icon${running || starting ? ' spin' : ''}`} />
          {running ? 'Search running' : starting ? 'Starting…' : 'Run again'}
        </button>
      </header>

      {error && <p className="form-error" role="alert">{error}</p>}
      <RunTracker run={run} />
      <RunProblem run={run} />

      {(candidates.length > 0 || lowFitCount > 0 || rejectedCount > 0) && (
        <>
          <StatsStrip shown={shown} />
          <div className="toolbar" role="group" aria-label="Filter and sort">
            <div className="toolbar-filters">
              <Toggle checked={onlyLocation} onChange={setOnlyLocation}>
                Only {locationLabel(criteria.work_location)}
              </Toggle>
              <label className="inline-field">
                <span>Min. years</span>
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
              {lowFitCount > 0 && (
                <Toggle checked={showHidden} onChange={setShowHidden}>
                  Show {lowFitCount} below fit {minRoleFit}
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
              <select value={sortBy} onChange={(event) => setSortBy(event.target.value)}>
                <option value="score">Match score</option>
                <option value="role">Role fit</option>
                <option value="experience">Experience</option>
              </select>
            </label>
          </div>
          <p className="toolbar-count" aria-live="polite">
            {shown.length > listed.length ? 'Showing top' : 'Showing'} {listed.length} of {shown.length}
            {!showHidden && lowFitCount > 0 && ` · ${lowFitCount} below role fit ${minRoleFit} hidden`}
            {!showRejected && rejectedCount > 0 && ` · ${rejectedCount} rejected hidden`}
          </p>
        </>
      )}

      {listed.length ? (
        <>
          <ol className="candidate-list">
            {listed.map((candidate, index) => (
              <CandidateCard
                key={candidate.candidate_id}
                candidate={candidate}
                rank={index + 1}
                index={index}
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
      ) : running && !candidates.length ? (
        <SkeletonList />
      ) : (
        <div className="empty-state">
          <span className="empty-icon" aria-hidden="true"><UsersIcon /></span>
          <h2>
            {filteredOut > 0
              ? 'No candidates match these filters'
              : lowFitCount > 0
                ? `No one at role fit ${minRoleFit} or above yet`
                : 'No candidates found'}
          </h2>
          <p>
            {filteredOut > 0
              ? `${filteredOut} scored ${filteredOut === 1 ? 'person is' : 'people are'} hidden by the filters. Turn one off to see them.`
              : lowFitCount > 0
                ? `${lowFitCount} scored ${lowFitCount === 1 ? 'person is' : 'people are'} below role fit ${minRoleFit}. Run the search again to fetch more people, or show the hidden ones.`
                : 'Try a broader role name or the other city.'}
          </p>
          {lowFitCount > 0 && !showHidden && filteredOut === 0 && (
            <button className="button button-secondary" type="button" onClick={() => setShowHidden(true)}>
              Show {lowFitCount} hidden
            </button>
          )}
        </div>
      )}
    </section>
  );
}

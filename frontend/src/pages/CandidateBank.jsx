import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import {
  apiRequest,
  applyTag,
  deleteTag,
  rejectCandidates,
  restoreCandidates,
  untag,
} from '../api.js';
import {
  Avatar,
  BriefcaseIcon,
  BuildingIcon,
  FilterIcon,
  MapPinIcon,
  RejectButton,
  SearchIcon,
  TagIcon,
  TagPicker,
  Toggle,
  UndoIcon,
  UsersIcon,
  XIcon,
} from '../components.jsx';
import { formatYears, initials, plural, relativeTime, roleLabel, scoreTone } from '../format.js';

const TEXT_FILTERS = ['q', 'company', 'title'];
const LOCATIONS = [
  ['mangaluru', 'Mangaluru'],
  ['udupi', 'Udupi'],
  ['elsewhere', 'Elsewhere'],
];
// Every URL parameter that narrows the list (sort and page do not).
const FILTER_KEYS = [
  'q', 'min_years', 'max_years', 'location', 'company', 'current_company_only',
  'title', 'role', 'min_fit', 'job_hopper', 'employment', 'tags', 'show_rejected',
];

function listParam(params, key) {
  return (params.get(key) || '').split(',').filter(Boolean);
}

/** Text inputs update the URL 300 ms after typing stops. */
function useDebouncedParams(params, setParam) {
  const [draft, setDraft] = useState(() =>
    Object.fromEntries(TEXT_FILTERS.map((key) => [key, params.get(key) || ''])),
  );
  const timer = useRef(null);
  useEffect(() => {
    // Back/forward or "Clear all" changed the URL: show its values, unless
    // the recruiter is still typing (their text is about to be applied).
    if (timer.current) return;
    setDraft(Object.fromEntries(TEXT_FILTERS.map((key) => [key, params.get(key) || ''])));
  }, [params]);
  useEffect(() => () => clearTimeout(timer.current), []);
  function change(key, value) {
    setDraft((current) => ({ ...current, [key]: value }));
    clearTimeout(timer.current);
    timer.current = setTimeout(() => {
      timer.current = null;
      setParam(key, value.trim());
    }, 300);
  }
  return [draft, change];
}

function FilterPanel({ params, setParam, clearAll, facets, onDeleteTag, open }) {
  const [draft, changeText] = useDebouncedParams(params, setParam);
  const locations = listParam(params, 'location');
  const tags = listParam(params, 'tags');
  const active = FILTER_KEYS.filter((key) => params.get(key)).length;

  function toggleInList(key, values, value) {
    const next = values.includes(value) ? values.filter((item) => item !== value) : [...values, value];
    setParam(key, next.join(','));
  }

  return (
    <aside className={`bank-filters card${open ? ' is-open' : ''}`} aria-label="Filters">
      <div className="bank-filters-head">
        <h2><FilterIcon className="icon icon-sm" /> Filters</h2>
        {active > 0 && (
          <button className="link-button" type="button" onClick={clearAll}>Clear all</button>
        )}
      </div>

      <label className="filter-search">
        <SearchIcon className="icon icon-sm" />
        <span className="visually-hidden">Search candidates</span>
        <input
          type="search"
          placeholder="Name, skill, company…"
          value={draft.q}
          onChange={(event) => changeText('q', event.target.value)}
        />
      </label>

      <fieldset className="filter-group">
        <legend>Experience (years)</legend>
        <div className="filter-range">
          <input
            type="number" inputMode="decimal" min="0" max="60" step="0.5" placeholder="Min"
            aria-label="Minimum years" value={params.get('min_years') || ''}
            onChange={(event) => setParam('min_years', event.target.value)}
          />
          <span aria-hidden="true">to</span>
          <input
            type="number" inputMode="decimal" min="0" max="60" step="0.5" placeholder="Max"
            aria-label="Maximum years" value={params.get('max_years') || ''}
            onChange={(event) => setParam('max_years', event.target.value)}
          />
        </div>
      </fieldset>

      <fieldset className="filter-group">
        <legend>Location</legend>
        <div className="filter-chips">
          {LOCATIONS.map(([value, label]) => (
            <label className="check-chip" key={value}>
              <input
                type="checkbox"
                checked={locations.includes(value)}
                onChange={() => toggleInList('location', locations, value)}
              />
              <span>{label}</span>
            </label>
          ))}
        </div>
      </fieldset>

      <fieldset className="filter-group">
        <legend>Company</legend>
        <input
          className="filter-input" placeholder="Infosys, TCS…" aria-label="Company"
          value={draft.company} onChange={(event) => changeText('company', event.target.value)}
        />
        <label className="filter-check">
          <input
            type="checkbox"
            checked={params.get('current_company_only') === '1'}
            onChange={(event) => setParam('current_company_only', event.target.checked ? '1' : '')}
          />
          Current company only
        </label>
      </fieldset>

      <fieldset className="filter-group">
        <legend>Job title or field</legend>
        <input
          className="filter-input" placeholder="Data, QA, AI/ML…" aria-label="Job title or field"
          value={draft.title} onChange={(event) => changeText('title', event.target.value)}
        />
      </fieldset>

      <fieldset className="filter-group">
        <legend>Score</legend>
        <select
          className="filter-input" aria-label="Score for role"
          value={params.get('role') || ''} onChange={(event) => setParam('role', event.target.value)}
        >
          <option value="">Best across roles</option>
          {facets.roles.map((role) => (
            <option key={role.role_query} value={role.role_query}>
              {roleLabel(role.role_query)} ({role.count})
            </option>
          ))}
        </select>
        <select
          className="filter-input" aria-label="Minimum role fit"
          value={params.get('min_fit') || ''} onChange={(event) => setParam('min_fit', event.target.value)}
        >
          <option value="">Any role fit</option>
          <option value="50">Role fit 50+</option>
          <option value="60">Role fit 60+</option>
          <option value="70">Role fit 70+</option>
          <option value="80">Role fit 80+</option>
        </select>
      </fieldset>

      <fieldset className="filter-group">
        <legend>Career</legend>
        <select
          className="filter-input" aria-label="Job hoppers"
          value={params.get('job_hopper') || ''} onChange={(event) => setParam('job_hopper', event.target.value)}
        >
          <option value="">Job hoppers: show</option>
          <option value="hide">Job hoppers: hide</option>
          <option value="only">Job hoppers only</option>
        </select>
        <select
          className="filter-input" aria-label="Employment"
          value={params.get('employment') || ''} onChange={(event) => setParam('employment', event.target.value)}
        >
          <option value="">Employed or not</option>
          <option value="employed">Currently employed</option>
          <option value="not_employed">Not currently employed</option>
        </select>
        <p className="filter-help">Job hopper: 3+ finished jobs averaging under 18 months. Promotions at one company and internships don&apos;t count.</p>
      </fieldset>

      <fieldset className="filter-group">
        <legend>Tags</legend>
        {facets.tags.length ? (
          <ul className="filter-tags">
            {facets.tags.map((tag) => (
              <li key={tag.id}>
                <label className="check-chip">
                  <input
                    type="checkbox"
                    checked={tags.includes(tag.id)}
                    onChange={() => toggleInList('tags', tags, tag.id)}
                  />
                  <span><TagIcon className="icon icon-xs" /> {tag.name} <small>{tag.count}</small></span>
                </label>
                <button
                  className="icon-button" type="button" aria-label={`Delete tag ${tag.name}`}
                  onClick={() => onDeleteTag(tag)}
                >
                  <XIcon className="icon icon-xs" />
                </button>
              </li>
            ))}
          </ul>
        ) : (
          <p className="filter-help">Select candidates and use Add tag to group them, for example “December 2026”.</p>
        )}
      </fieldset>

      <div className="filter-group filter-rejected">
        <Toggle
          checked={params.get('show_rejected') === '1'}
          onChange={(checked) => setParam('show_rejected', checked ? '1' : '')}
        >
          Show rejected{facets.rejected_count ? ` (${facets.rejected_count})` : ''}
        </Toggle>
      </div>
    </aside>
  );
}

function BankRow({ candidate, selected, onSelect, roleFilter }) {
  const fit = candidate.fit;
  const scoreLabel = roleFilter ? `${roleLabel(roleFilter)} fit` : 'best fit';
  return (
    <li className={`bank-row${selected ? ' is-selected' : ''}${candidate.rejected ? ' is-rejected' : ''}`}>
      <label className="bank-select">
        <input type="checkbox" checked={selected} onChange={(event) => onSelect(event.target.checked)} />
        <span className="visually-hidden">Select {candidate.name}</span>
      </label>
      <Link className="bank-link" to={`/candidates/${candidate.candidate_id}`}>
        <Avatar name={candidate.name} initials={initials(candidate.name)} />
        <div className="bank-main">
          <div className="bank-title">
            <h2>{candidate.name}</h2>
            {candidate.rejected && <span className="flag flag-rejected">Rejected</span>}
            {candidate.job_hopper && (
              <span className="flag flag-warn">Job hopper · avg {candidate.avg_tenure_months} mo</span>
            )}
            {candidate.currently_employed === false && <span className="flag">Not employed</span>}
          </div>
          <p className="bank-role">
            <BriefcaseIcon className="icon icon-xs" />
            {candidate.current_role || candidate.headline || 'Role not stated'}
            {candidate.current_company && <span className="muted"> at {candidate.current_company}</span>}
          </p>
          <p className="bank-facts">
            <span><MapPinIcon className="icon icon-xs" /> {candidate.work_location || 'Location not stated'}</span>
            <span><BuildingIcon className="icon icon-xs" /> {formatYears(candidate.total_experience_years)}</span>
            <span>Added {relativeTime(candidate.created_at)}</span>
          </p>
          {(candidate.scores.length > 0 || candidate.tags.length > 0) && (
            <ul className="bank-chips">
              {candidate.scores.slice(0, 4).map((score) => (
                <li key={score.role_query} className={`score-chip score-${scoreTone(score.ai_score)}`}>
                  {roleLabel(score.role_query)} <strong>{score.ai_score}</strong>
                </li>
              ))}
              {candidate.tags.map((tag) => (
                <li key={tag.id} className="tag-chip"><TagIcon className="icon icon-xs" /> {tag.name}</li>
              ))}
            </ul>
          )}
          {candidate.rejected && candidate.rejection_reason && (
            <p className="bank-reason">Reason: {candidate.rejection_reason}</p>
          )}
        </div>
        <div className={`bank-score score-${scoreTone(fit)}`}>
          <strong>{fit ?? '–'}</strong>
          <span>{fit == null ? 'not scored' : scoreLabel}</span>
        </div>
      </Link>
    </li>
  );
}

export default function CandidateBank() {
  const [params, setParams] = useSearchParams();
  const [data, setData] = useState(null);
  const [pages, setPages] = useState(1);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);
  const [selected, setSelected] = useState(() => new Set());
  const [panelOpen, setPanelOpen] = useState(false);
  const [notice, setNotice] = useState('');
  const queryKey = params.toString();

  const setParam = useCallback((key, value) => {
    // Start from the live URL: a debounced text update may run after other
    // filters changed, and the router's own copy can be a render behind.
    const next = new URLSearchParams(window.location.search);
    if (value) next.set(key, value);
    else next.delete(key);
    setParams(next, { replace: true });
  }, [setParams]);

  const load = useCallback(async (pageCount) => {
    setLoading(true);
    try {
      const results = [];
      for (let page = 1; page <= pageCount; page += 1) {
        const query = new URLSearchParams(queryKey);
        query.set('page', String(page));
        results.push(await apiRequest(`/api/candidates?${query.toString()}`));
        if (results[results.length - 1].candidates.length < results[0].page_size) break;
      }
      setData({ ...results[0], candidates: results.flatMap((result) => result.candidates) });
      setError('');
    } catch (requestError) {
      setError(requestError.message);
    } finally {
      setLoading(false);
    }
  }, [queryKey]);

  useEffect(() => {
    setPages(1);
    setSelected(new Set());  // never act on people a new filter hides
    load(1);
  }, [load]);

  const candidates = data?.candidates || [];
  const facets = data?.facets || { roles: [], tags: [], rejected_count: 0 };
  const selectedRows = useMemo(
    () => candidates.filter((candidate) => selected.has(candidate.candidate_id)),
    [candidates, selected],
  );
  const selectedIds = selectedRows.map((candidate) => candidate.candidate_id);
  const anyRejected = selectedRows.some((candidate) => candidate.rejected);
  const anyActive = selectedRows.some((candidate) => !candidate.rejected);
  const tagFilter = listParam(params, 'tags');
  const singleTag = tagFilter.length === 1 ? facets.tags.find((tag) => tag.id === tagFilter[0]) : null;
  const allShownSelected = candidates.length > 0 && candidates.every((c) => selected.has(c.candidate_id));
  const activeFilters = FILTER_KEYS.filter((key) => params.get(key)).length;

  function select(id, on) {
    setSelected((current) => {
      const next = new Set(current);
      if (on) next.add(id);
      else next.delete(id);
      return next;
    });
  }

  async function act(action, message) {
    await action();
    setSelected(new Set());
    setNotice(message);
    await load(pages);
  }

  async function onDeleteTag(tag) {
    const ok = window.confirm(
      `Delete the tag “${tag.name}”? It is removed from ${plural(tag.count, 'candidate')}; the candidates stay.`,
    );
    if (!ok) return;
    try {
      await deleteTag(tag.id);
      if (tagFilter.includes(tag.id)) setParam('tags', tagFilter.filter((id) => id !== tag.id).join(','));
      else await load(pages);
      setNotice(`Deleted the tag “${tag.name}”.`);
    } catch (requestError) {
      setError(requestError.message);
    }
  }

  useEffect(() => {
    if (!notice) return undefined;
    const timer = setTimeout(() => setNotice(''), 4000);
    return () => clearTimeout(timer);
  }, [notice]);

  const roleFilter = params.get('role');
  return (
    <section className="bank-page" aria-labelledby="bank-title">
      <header className="bank-header">
        <div>
          <p className="eyebrow">Candidate Bank</p>
          <h1 id="bank-title">Every candidate on file</h1>
          <p className="bank-sub">
            Everyone found by any search, in one place. Filtering is instant and uses no Apify or Gemini credit.
          </p>
        </div>
        <button
          className="button button-secondary bank-filter-toggle"
          type="button"
          aria-expanded={panelOpen}
          onClick={() => setPanelOpen(!panelOpen)}
        >
          <FilterIcon className="icon icon-sm" /> Filters{activeFilters ? ` (${activeFilters})` : ''}
        </button>
      </header>

      <div className="bank-layout">
        <FilterPanel
          params={params}
          setParam={setParam}
          clearAll={() => setParams(params.get('sort') ? { sort: params.get('sort') } : {}, { replace: true })}
          facets={facets}
          onDeleteTag={onDeleteTag}
          open={panelOpen}
        />

        <div className="bank-results">
          <div className="bank-toolbar">
            <label className="bank-select-all">
              <input
                type="checkbox"
                checked={allShownSelected}
                disabled={!candidates.length}
                onChange={(event) =>
                  setSelected(event.target.checked ? new Set(candidates.map((c) => c.candidate_id)) : new Set())
                }
              />
              <span className="visually-hidden">Select all shown</span>
            </label>
            <p className="bank-count" aria-live="polite">
              {data ? (
                <>
                  <strong>{data.total}</strong> {data.total === 1 ? 'candidate' : 'candidates'}
                  {activeFilters > 0 && <span className="muted"> of {data.pool_size} in the bank</span>}
                </>
              ) : 'Loading…'}
            </p>
            <label className="inline-field">
              <span>Sort</span>
              <select value={params.get('sort') || 'fit'} onChange={(event) => setParam('sort', event.target.value === 'fit' ? '' : event.target.value)}>
                <option value="fit">Best fit</option>
                <option value="experience">Experience</option>
                <option value="recent">Recently added</option>
                <option value="name">Name</option>
              </select>
            </label>
          </div>

          {selectedIds.length > 0 && (
            <div className="selection-bar" role="region" aria-label="Selected candidates">
              <span className="selection-count">{`${selectedIds.length} selected`}</span>
              <TagPicker
                tags={facets.tags}
                onApply={(tag) => act(
                  () => applyTag(tag, selectedIds),
                  `Tagged ${plural(selectedIds.length, 'candidate')} “${tag.name}”.`,
                )}
              />
              {singleTag && (
                <button
                  className="button button-secondary button-sm"
                  type="button"
                  onClick={() => act(
                    () => untag(singleTag.id, selectedIds),
                    `Removed “${singleTag.name}” from ${plural(selectedIds.length, 'candidate')}.`,
                  ).catch((requestError) => setError(requestError.message))}
                >
                  <XIcon className="icon icon-sm" /> Remove from “{singleTag.name}”
                </button>
              )}
              {anyActive && (
                <RejectButton
                  count={selectedRows.filter((c) => !c.rejected).length}
                  onReject={(reason) => act(
                    () => rejectCandidates(selectedRows.filter((c) => !c.rejected).map((c) => c.candidate_id), reason),
                    'Rejected. They stay in the database; turn on Show rejected to see them.',
                  )}
                />
              )}
              {anyRejected && (
                <button
                  className="button button-secondary button-sm"
                  type="button"
                  onClick={() => act(
                    () => restoreCandidates(selectedRows.filter((c) => c.rejected).map((c) => c.candidate_id)),
                    'Restored.',
                  ).catch((requestError) => setError(requestError.message))}
                >
                  <UndoIcon className="icon icon-sm" /> Restore
                </button>
              )}
              <button className="link-button" type="button" onClick={() => setSelected(new Set())}>Clear</button>
            </div>
          )}

          {notice && <p className="bank-notice" role="status">{notice}</p>}
          {error && <p className="form-error" role="alert">{error}</p>}

          {candidates.length > 0 ? (
            <>
              <ol className="bank-list" aria-busy={loading}>
                {candidates.map((candidate) => (
                  <BankRow
                    key={candidate.candidate_id}
                    candidate={candidate}
                    selected={selected.has(candidate.candidate_id)}
                    onSelect={(on) => select(candidate.candidate_id, on)}
                    roleFilter={roleFilter}
                  />
                ))}
              </ol>
              {data.total > candidates.length && (
                <button
                  className="button button-secondary show-more"
                  type="button"
                  disabled={loading}
                  onClick={() => {
                    const next = pages + 1;
                    setPages(next);
                    load(next);
                  }}
                >
                  {loading ? 'Loading…' : `Show ${Math.min(data.page_size, data.total - candidates.length)} more`}
                </button>
              )}
            </>
          ) : loading ? (
            <ol className="bank-list" aria-hidden="true">
              {[0, 1, 2, 3].map((key) => <li key={key} className="skeleton bank-skeleton" />)}
            </ol>
          ) : (
            <div className="empty-state">
              <span className="empty-icon" aria-hidden="true"><UsersIcon /></span>
              <h2>{activeFilters ? 'No candidates match these filters' : 'No candidates yet'}</h2>
              <p>
                {activeFilters
                  ? 'Loosen a filter or clear them all.'
                  : 'Run a search from the dashboard; everyone it finds lands here.'}
              </p>
              {activeFilters > 0 && (
                <button
                  className="button button-secondary"
                  type="button"
                  onClick={() => setParams({}, { replace: true })}
                >
                  Clear all filters
                </button>
              )}
            </div>
          )}
        </div>
      </div>
    </section>
  );
}

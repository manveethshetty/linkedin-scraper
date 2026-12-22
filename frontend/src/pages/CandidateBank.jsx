import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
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
  CandidateFlags,
  CheckIcon,
  EmptyState,
  ErrorState,
  FilterButton,
  RejectButton,
  ScoreBar,
  SearchIcon,
  SkeletonRows,
  shouldOpenRow,
  TagPicker,
  UndoIcon,
  TrashIcon,
  XIcon,
} from '../components.jsx';
import { formatYears, initials, plural, relativeTime, roleLabel } from '../format.js';
import { useSearches } from '../SearchTable.jsx';
import { useWorkspace } from '../workspace.jsx';

const TEXT_FILTERS = ['q', 'company', 'title'];
// show_rejected: '' active people only, 'only' rejected people only, '1' everyone.
const STATUSES = [
  ['', 'Active'],
  ['only', 'Rejected'],
  ['1', 'All'],
];
const LOCATIONS = [
  ['mangaluru', 'Mangaluru'],
  ['udupi', 'Udupi'],
  ['elsewhere', 'Elsewhere'],
];
// The list opens on Mangaluru: no location in the URL means Mangaluru, and
// "any" means every location.
const DEFAULT_LOCATION = 'mangaluru';
const LOCATION_CHOICES = [
  ['', 'Mangaluru'],
  ['udupi', 'Udupi'],
  ['elsewhere', 'Elsewhere'],
  ['any', 'Any location'],
];

function locationLabels(value) {
  if (!value) return 'Mangaluru';
  if (value === 'any') return 'Any location';
  return value.split(',').map((key) => LOCATIONS.find(([k]) => k === key)?.[1] || key).join(', ');
}

/** The API query for a page of the list, with the default location applied. */
function apiQuery(queryKey, page) {
  const query = new URLSearchParams(queryKey);
  const location = query.get('location');
  if (!location) query.set('location', DEFAULT_LOCATION);
  else if (location === 'any') query.delete('location');
  query.set('page', String(page));
  return query.toString();
}
const FIT_FLOORS = ['50', '60', '70', '80'];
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
    // Back/forward or "Clear filters" changed the URL: show its values, unless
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
  function setNow(key, value) {
    clearTimeout(timer.current);
    timer.current = null;
    setDraft((current) => ({ ...current, [key]: value }));
    setParam(key, value.trim());
  }
  return [draft, change, setNow];
}

function CheckRow({ checked, onChange, children, count }) {
  return (
    <label className="check-row">
      <input type="checkbox" checked={checked} onChange={(event) => onChange(event.target.checked)} />
      <span>{children}</span>
      {count != null && <span className="menu-count">{count}</span>}
    </label>
  );
}

function RadioRows({ name, value, options, onChange }) {
  return (
    <div className="check-list" role="radiogroup">
      {options.map(([optionValue, label]) => (
        <label className="check-row" key={optionValue || 'default'}>
          <input type="radio" name={name} checked={value === optionValue} onChange={() => onChange(optionValue)} />
          <span>{label}</span>
        </label>
      ))}
    </div>
  );
}

function TagsFilter({ facets, selected, onToggle, onDelete }) {
  const [confirming, setConfirming] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  if (confirming) {
    return (
      <div className="confirm">
        <p className="popover-title">
          Delete the tag “{confirming.name}”? It is removed from {plural(confirming.count, 'candidate')}; the candidates stay.
        </p>
        <div className="confirm-actions">
          <button className="button button-secondary button-sm" type="button" autoFocus onClick={() => setConfirming(null)}>Cancel</button>
          <button
            className="button button-danger button-sm"
            type="button"
            disabled={busy}
            onClick={async () => {
              setBusy(true);
              setError('');
              try {
                await onDelete(confirming);
                setConfirming(null);
              } catch (requestError) {
                setError(requestError.message);
              } finally {
                setBusy(false);
              }
            }}
          >
            {busy ? 'Deleting…' : 'Delete tag'}
          </button>
        </div>
        {error && <p className="field-error" role="alert">{error}</p>}
      </div>
    );
  }
  if (!facets.tags.length) {
    return <p className="popover-help">No tags yet. Select candidates and use Add tag to group them, for example “December 2026”.</p>;
  }
  return (
    <div className="check-list">
      {facets.tags.map((tag) => (
        <div className="tag-row" key={tag.id}>
          <CheckRow checked={selected.includes(tag.id)} onChange={() => onToggle(tag.id)} count={tag.count}>
            {tag.name}
          </CheckRow>
          <button
            className="icon-button icon-button-danger"
            type="button"
            aria-label={`Delete tag ${tag.name}`}
            title={`Delete tag ${tag.name}`}
            onClick={() => setConfirming(tag)}
          >
            <TrashIcon className="icon icon-sm" />
          </button>
        </div>
      ))}
    </div>
  );
}

/** Job title: type to search; roles from past searches are suggested. */
function TitleFilter({ text, onType, onPick, suggestions, close }) {
  const [active, setActive] = useState(-1);
  const query = text.trim();
  const lower = query.toLowerCase();
  const matches = suggestions.filter((role) => !lower || role.toLowerCase().includes(lower)).slice(0, 8);
  const exact = matches.some((role) => role.toLowerCase() === lower);
  const options = [...matches, ...(query && !exact ? [{ typed: query }] : [])];

  function pick(option) {
    onPick(typeof option === 'string' ? option : option.typed);
    close();
  }

  function onKeyDown(event) {
    if (event.key === 'ArrowDown') {
      event.preventDefault();
      setActive((index) => Math.min(options.length - 1, index + 1));
    } else if (event.key === 'ArrowUp') {
      event.preventDefault();
      setActive((index) => Math.max(-1, index - 1));
    } else if (event.key === 'Enter') {
      event.preventDefault();
      if (active >= 0 && options[active]) pick(options[active]);
      else {
        onPick(query);
        close();
      }
    }
  }

  return (
    <div className="field">
      <label className="field-label" htmlFor="title-filter">Job title or field</label>
      <input
        id="title-filter"
        className="input"
        role="combobox"
        aria-expanded={options.length > 0}
        aria-controls="title-options"
        aria-activedescendant={active >= 0 ? `title-option-${active}` : undefined}
        aria-autocomplete="list"
        placeholder="Type a title, e.g. QA"
        autoComplete="off"
        autoFocus
        value={text}
        onChange={(event) => {
          setActive(-1);
          onType(event.target.value);
        }}
        onKeyDown={onKeyDown}
      />
      {matches.length > 0 && <p className="suggest-label">From your searches</p>}
      <ul className="menu-list" id="title-options" role="listbox" aria-label="Job title suggestions">
        {options.map((option, index) => (
          <li key={typeof option === 'string' ? option : `typed-${option.typed}`} role="presentation">
            <button
              id={`title-option-${index}`}
              type="button"
              role="option"
              aria-selected={index === active}
              tabIndex={-1}
              className={`menu-item${index === active ? ' is-active' : ''}`}
              onMouseEnter={() => setActive(index)}
              onClick={() => pick(option)}
            >
              {typeof option === 'string' ? option : <>Use “{option.typed}” as typed</>}
            </button>
          </li>
        ))}
      </ul>
      {text && (
        <button className="link-button" type="button" onClick={() => { onPick(''); close(); }}>
          Clear job title
        </button>
      )}
    </div>
  );
}

function FilterBar({ params, setParam, clearFilters, facets, onDeleteTag, titleSuggestions }) {
  const [draft, changeText, setTextNow] = useDebouncedParams(params, setParam);
  const locationParam = params.get('location') || '';
  const tags = listParam(params, 'tags');
  const status = params.get('show_rejected') || '';
  const minYears = params.get('min_years') || '';
  const maxYears = params.get('max_years') || '';
  const role = params.get('role') || '';
  const minFit = params.get('min_fit') || '';
  const hopper = params.get('job_hopper') || '';
  const employment = params.get('employment') || '';
  const active = FILTER_KEYS.filter((key) => params.get(key)).length;

  function setStatus(value) {
    setParam('show_rejected', value);
    // The rejected list reads best newest rejection first; leave that sort
    // when going back to active people, where it means nothing.
    if (value === 'only' && !params.get('sort')) setParam('sort', 'rejected');
    if (value === '' && params.get('sort') === 'rejected') setParam('sort', '');
  }

  function toggleInList(key, values, value) {
    const next = values.includes(value) ? values.filter((item) => item !== value) : [...values, value];
    setParam(key, next.join(','));
  }

  const locationValue = locationLabels(locationParam);
  const experienceValue = minYears && maxYears ? `${minYears}–${maxYears} yrs`
    : minYears ? `${minYears}+ yrs` : maxYears ? `up to ${maxYears} yrs` : '';
  const scoreValue = [role && roleLabel(role), minFit && `${minFit}+`].filter(Boolean).join(' · ');
  const careerValue = [
    hopper === 'hide' && 'No job hoppers',
    hopper === 'only' && 'Job hoppers',
    employment === 'employed' && 'Employed',
    employment === 'not_employed' && 'Not employed',
  ].filter(Boolean).join(' · ');
  const tagValue = tags.map((id) => facets.tags.find((tag) => tag.id === id)?.name).filter(Boolean).join(', ');
  const companyValue = draft.company && `${draft.company}${params.get('current_company_only') === '1' ? ' (current)' : ''}`;

  return (
    <div className="panel filter-bar" role="search" aria-label="Filter candidates">
      <div className="filter-bar-top">
        <label className="filter-search">
          <SearchIcon className="icon icon-sm" />
          <span className="visually-hidden">Search candidates</span>
          <input
            className="input"
            type="search"
            placeholder="Search name, skill or company"
            value={draft.q}
            onChange={(event) => changeText('q', event.target.value)}
          />
        </label>
        <label className="sort-field">
          <span>Sort</span>
          <select
            className="select"
            value={params.get('sort') || 'fit'}
            onChange={(event) => setParam('sort', event.target.value === 'fit' ? '' : event.target.value)}
          >
            <option value="fit">Highest role fit</option>
            <option value="experience">Most experience</option>
            <option value="recent">Recently found</option>
            <option value="name">Name</option>
            {status && <option value="rejected">Recently rejected</option>}
          </select>
        </label>
      </div>

      <div className="filter-row">
        <FilterButton label="Job title" value={draft.title}>
          {(close) => (
            <TitleFilter
              text={draft.title}
              onType={(value) => changeText('title', value)}
              onPick={(value) => setTextNow('title', value)}
              suggestions={titleSuggestions}
              close={close}
            />
          )}
        </FilterButton>

        <FilterButton label="Location" value={locationValue} isSet={Boolean(locationParam)}>
          <RadioRows
            name="bank-location"
            value={locationParam === 'mangaluru' ? '' : locationParam}
            onChange={(value) => setParam('location', value)}
            options={LOCATION_CHOICES}
          />
        </FilterButton>

        <FilterButton label="Experience" value={experienceValue}>
          <p className="popover-title">Years of experience</p>
          <div className="range-row">
            <input
              className="input input-number" type="number" inputMode="decimal" min="0" max="60" step="0.5"
              placeholder="Min" aria-label="Minimum years" value={minYears} autoFocus
              onChange={(event) => setParam('min_years', event.target.value)}
            />
            <span aria-hidden="true">to</span>
            <input
              className="input input-number" type="number" inputMode="decimal" min="0" max="60" step="0.5"
              placeholder="Max" aria-label="Maximum years" value={maxYears}
              onChange={(event) => setParam('max_years', event.target.value)}
            />
          </div>
          <p className="popover-help">Leave either side empty for no limit.</p>
        </FilterButton>

        <FilterButton label="Role fit" value={scoreValue}>
          <label className="field">
            <span className="field-label">Scored for role</span>
            <select className="select" value={role} onChange={(event) => setParam('role', event.target.value)}>
              <option value="">Best across roles</option>
              {facets.roles.map((item) => (
                <option key={item.role_query} value={item.role_query}>
                  {roleLabel(item.role_query)} ({item.count})
                </option>
              ))}
            </select>
          </label>
          <label className="field">
            <span className="field-label">Minimum role fit</span>
            <select className="select" value={minFit} onChange={(event) => setParam('min_fit', event.target.value)}>
              <option value="">Any</option>
              {FIT_FLOORS.map((floor) => <option key={floor} value={floor}>{floor} or more</option>)}
            </select>
          </label>
        </FilterButton>

        <FilterButton
          label="Status"
          value={status ? STATUSES.find(([value]) => value === status)?.[1] : ''}
        >
          <RadioRows
            name="bank-status"
            value={status}
            onChange={setStatus}
            options={STATUSES.map(([value, label]) => [
              value,
              value === 'only' && facets.rejected_count ? `${label} (${facets.rejected_count})` : label,
            ])}
          />
        </FilterButton>

        <FilterButton label="Company" value={companyValue}>
          <label className="field">
            <span className="field-label">Company, current or past</span>
            <input
              className="input" placeholder="Infosys, TCS…" autoFocus
              value={draft.company} onChange={(event) => changeText('company', event.target.value)}
            />
          </label>
          <CheckRow
            checked={params.get('current_company_only') === '1'}
            onChange={(on) => setParam('current_company_only', on ? '1' : '')}
          >
            Current company only
          </CheckRow>
        </FilterButton>

        <FilterButton label="Career" value={careerValue}>
          <label className="field">
            <span className="field-label">Job hoppers</span>
            <select className="select" value={hopper} onChange={(event) => setParam('job_hopper', event.target.value)}>
              <option value="">Show</option>
              <option value="hide">Hide</option>
              <option value="only">Only job hoppers</option>
            </select>
          </label>
          <label className="field">
            <span className="field-label">Employment</span>
            <select className="select" value={employment} onChange={(event) => setParam('employment', event.target.value)}>
              <option value="">Employed or not</option>
              <option value="employed">Currently employed</option>
              <option value="not_employed">Not currently employed</option>
            </select>
          </label>
          <p className="popover-help">
            Job hopper: 3 or more finished jobs averaging under 18 months. Promotions at one company and internships don&apos;t count.
          </p>
        </FilterButton>

        <FilterButton label="Tags" value={tagValue} align="right">
          <TagsFilter
            facets={facets}
            selected={tags}
            onToggle={(id) => toggleInList('tags', tags, id)}
            onDelete={onDeleteTag}
          />
        </FilterButton>

        {active > 0 && (
          <button className="link-button" type="button" onClick={clearFilters}>Clear filters</button>
        )}
      </div>
    </div>
  );
}

/** The role a row's fit belongs to: the filtered role, else the person's best. */
function fitRole(candidate, roleFilter) {
  if (roleFilter) return roleFilter;
  let best = null;
  for (const score of candidate.scores || []) {
    if (!best || score.ai_score > best.ai_score) best = score;
  }
  return best?.role_query || '';
}

function CandidateRow({ candidate, selected, onSelect, roleFilter }) {
  const navigate = useNavigate();
  const role = fitRole(candidate, roleFilter);
  const href = `/candidates/${candidate.candidate_id}${role ? `?role=${encodeURIComponent(role)}` : ''}`;
  const title = candidate.current_role || candidate.headline || 'Role not stated';
  return (
    <tr
      className={`is-clickable${selected ? ' is-selected' : ''}${candidate.rejected ? ' is-rejected' : ''}`}
      onClick={(event) => {
        if (shouldOpenRow(event)) navigate(href);
      }}
    >
      <td className="col-check">
        <input
          type="checkbox"
          checked={selected}
          onChange={(event) => onSelect(event.target.checked)}
          aria-label={`Select ${candidate.name}`}
        />
      </td>
      <td className="cell-main">
        <div className="cell-person">
          <Avatar initials={initials(candidate.name)} />
          <div className="person-text">
            <Link className="person-name" to={href}>{candidate.name}</Link>
            <span className="person-title">{title}</span>
            <CandidateFlags candidate={candidate} />
            {candidate.rejected && candidate.rejection_reason && (
              <span className="person-title">Reason: {candidate.rejection_reason}</span>
            )}
          </div>
        </div>
      </td>
      <td data-label="Company">{candidate.current_company || <span className="muted">Not stated</span>}</td>
      <td data-label="Experience" className="num nowrap">{formatYears(candidate.total_experience_years)}</td>
      <td data-label="Location" title={candidate.work_location || undefined}>
        {candidate.work_location ? candidate.work_location.split(',')[0] : <span className="muted">Not stated</span>}
      </td>
      <td
        data-label="Found"
        className="muted nowrap"
        title={`Found ${new Date(candidate.created_at).toLocaleDateString()}${
          candidate.last_seen_at ? ` · last seen in a search ${relativeTime(candidate.last_seen_at)}` : ''}`}
      >
        {relativeTime(candidate.created_at)}
      </td>
      <td data-label="Role fit" className="col-score">
        {candidate.fit == null ? (
          <span className="muted">Not scored</span>
        ) : (
          <ScoreBar score={candidate.fit} caption={roleLabel(role)} label={`Role fit ${candidate.fit} for ${roleLabel(role)}`} />
        )}
      </td>
    </tr>
  );
}

export default function CandidateBank() {
  const [params, setParams] = useSearchParams();
  const { refresh } = useWorkspace();
  const [data, setData] = useState(null);
  const [pages, setPages] = useState(1);
  const [error, setError] = useState('');
  const [actionError, setActionError] = useState('');
  const [loading, setLoading] = useState(true);
  const [selected, setSelected] = useState(() => new Set());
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
        results.push(await apiRequest(`/api/candidates?${apiQuery(queryKey, page)}`));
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

  useEffect(() => {
    if (!notice) return undefined;
    const timer = setTimeout(() => setNotice(''), 5000);
    return () => clearTimeout(timer);
  }, [notice]);

  const candidates = data?.candidates || [];
  const facets = data?.facets || { roles: [], tags: [], rejected_count: 0 };
  const selectedRows = useMemo(
    () => candidates.filter((candidate) => selected.has(candidate.candidate_id)),
    [candidates, selected],
  );
  const selectedIds = selectedRows.map((candidate) => candidate.candidate_id);
  const activeSelected = selectedRows.filter((candidate) => !candidate.rejected);
  const rejectedSelected = selectedRows.filter((candidate) => candidate.rejected);
  const tagFilter = listParam(params, 'tags');
  const singleTag = tagFilter.length === 1 ? facets.tags.find((tag) => tag.id === tagFilter[0]) : null;
  const allShownSelected = candidates.length > 0 && candidates.every((c) => selected.has(c.candidate_id));
  const activeFilters = FILTER_KEYS.filter((key) => params.get(key)).length;
  const roleFilter = params.get('role');
  const { searches } = useSearches();
  const titleSuggestions = useMemo(() => {
    const seen = new Map();
    const names = [
      ...(searches || []).map((search) => search.criteria.technical_role),
      ...facets.roles.map((item) => roleLabel(item.role_query)),
    ];
    for (const name of names) {
      const key = name.trim().toLowerCase();
      if (key && !seen.has(key)) seen.set(key, name.trim());
    }
    return [...seen.values()];
  }, [searches, facets.roles]);

  function select(id, on) {
    setSelected((current) => {
      const next = new Set(current);
      if (on) next.add(id);
      else next.delete(id);
      return next;
    });
  }

  async function act(action, message) {
    setActionError('');
    await action();
    setSelected(new Set());
    setNotice(message);
    refresh();
    await load(pages);
  }

  function actOrReport(action, message) {
    act(action, message).catch((requestError) => setActionError(requestError.message));
  }

  async function onDeleteTag(tag) {
    await deleteTag(tag.id);
    if (tagFilter.includes(tag.id)) setParam('tags', tagFilter.filter((id) => id !== tag.id).join(','));
    else await load(pages);
    setNotice(`Deleted the tag “${tag.name}”.`);
  }

  const clearFilters = () => {
    const sort = params.get('sort');
    setParams(sort && sort !== 'rejected' ? { sort } : {}, { replace: true });
  };

  let body;
  if (error && !data) {
    body = <ErrorState message={`Could not load candidates. ${error}`} onRetry={() => load(pages)} />;
  } else if (!data) {
    body = <SkeletonRows rows={6} columns={5} />;
  } else if (!candidates.length) {
    body = (
      <EmptyState
        title={params.get('show_rejected') === 'only' && activeFilters === 1
          ? 'Nobody has been rejected'
          : activeFilters ? 'No candidates match these filters'
            : data.pool_size ? 'Nobody in Mangaluru yet' : 'No candidates yet'}
        action={activeFilters > 0 ? (
          <button className="button button-secondary" type="button" onClick={clearFilters}>Clear filters</button>
        ) : data.pool_size > 0 && (
          <button className="button button-secondary" type="button" onClick={() => setParam('location', 'any')}>Show every location</button>
        )}
      >
        {activeFilters ? 'Loosen a filter or clear them all.'
          : data.pool_size ? 'The list opens on Mangaluru. Choose another location to see the rest.'
            : 'Run a search and everyone it finds is listed here.'}
      </EmptyState>
    );
  } else {
    body = (
      <>
        <div className="table-wrap">
          <table className="data-table stack-table" aria-busy={loading}>
            <thead>
              <tr>
                <th scope="col" className="col-check">
                  <input
                    type="checkbox"
                    checked={allShownSelected}
                    onChange={(event) =>
                      setSelected(event.target.checked ? new Set(candidates.map((c) => c.candidate_id)) : new Set())
                    }
                    aria-label="Select all shown candidates"
                  />
                </th>
                <th scope="col">Candidate</th>
                <th scope="col">Company</th>
                <th scope="col">Experience</th>
                <th scope="col">Location</th>
                <th scope="col" title="When the person's profile was first fetched">Found</th>
                <th scope="col" className="col-score" title="How well the person fits the role alone, from the AI assessment">
                  Role fit
                </th>
              </tr>
            </thead>
            <tbody>
              {candidates.map((candidate) => (
                <CandidateRow
                  key={candidate.candidate_id}
                  candidate={candidate}
                  selected={selected.has(candidate.candidate_id)}
                  onSelect={(on) => select(candidate.candidate_id, on)}
                  roleFilter={roleFilter}
                />
              ))}
            </tbody>
          </table>
        </div>
        <div className="table-foot">
          <span>
            Showing {candidates.length} of {data.total}
          </span>
          {data.total > candidates.length && (
            <button
              className="button button-secondary button-sm"
              type="button"
              disabled={loading}
              onClick={() => {
                const next = pages + 1;
                setPages(next);
                load(next);
              }}
            >
              {loading ? 'Loading…' : `Load ${Math.min(data.page_size, data.total - candidates.length)} more`}
            </button>
          )}
        </div>
      </>
    );
  }

  return (
    <section aria-labelledby="bank-title">
      <header className="page-header">
        <div>
          <h1 id="bank-title">Candidates</h1>
          <p className="page-sub" aria-live="polite">
            {data
              ? `${plural(data.total, 'candidate')} shown, of ${data.pool_size} on file. Role fit is how well a person fits the role alone.`
              : 'Everyone found by any search.'}
          </p>
        </div>
      </header>

      <FilterBar
        params={params}
        setParam={setParam}
        clearFilters={clearFilters}
        facets={facets}
        onDeleteTag={onDeleteTag}
        titleSuggestions={titleSuggestions}
      />

      <div className="section-gap" />

      {selectedIds.length > 0 && (
        <div className="selection-bar" role="region" aria-label="Selected candidates">
          <span className="selection-count">{selectedIds.length} selected</span>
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
              onClick={() => actOrReport(
                () => untag(singleTag.id, selectedIds),
                `Removed “${singleTag.name}” from ${plural(selectedIds.length, 'candidate')}.`,
              )}
            >
              <XIcon className="icon icon-sm" /> Remove from “{singleTag.name}”
            </button>
          )}
          {activeSelected.length > 0 && (
            <RejectButton
              count={activeSelected.length}
              onReject={(reason) => act(
                () => rejectCandidates(activeSelected.map((c) => c.candidate_id), reason),
                `Rejected ${plural(activeSelected.length, 'candidate')}. Set Status to Rejected to see them.`,
              )}
            />
          )}
          {rejectedSelected.length > 0 && (
            <button
              className="button button-secondary button-sm"
              type="button"
              onClick={() => actOrReport(
                () => restoreCandidates(rejectedSelected.map((c) => c.candidate_id)),
                `Restored ${plural(rejectedSelected.length, 'candidate')}.`,
              )}
            >
              <UndoIcon className="icon icon-sm" /> Restore
            </button>
          )}
          <button className="link-button" type="button" onClick={() => setSelected(new Set())}>Clear selection</button>
        </div>
      )}

      {notice && (
        <div className="notice notice-success" role="status">
          <CheckIcon className="icon" /> <p>{notice}</p>
        </div>
      )}
      {actionError && <ErrorState message={actionError} />}
      {error && data && <ErrorState message={`Could not refresh the list. ${error}`} onRetry={() => load(pages)} />}

      <div className="panel">{body}</div>
    </section>
  );
}

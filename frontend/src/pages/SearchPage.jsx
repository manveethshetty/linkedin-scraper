import { useEffect, useMemo, useRef, useState } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import { submitSearch } from '../api.js';
import { RoleCombobox, TitleChips } from '../RolePicker.jsx';
import { findRole, suggestTitles, titleOptions, useRoles } from '../roles.js';
import SearchTable, { useSearches } from '../SearchTable.jsx';
import {
  estimateFetchCost,
  formatUsd,
  lastProfileCount,
  MAX_PROFILES_TO_FETCH,
  parseProfileCount,
  rememberProfileCount,
} from '../format.js';

const LOCATIONS = [
  { value: 'Mangaluru', label: 'Mangaluru' },
  { value: 'Udupi', label: 'Udupi' },
  { value: 'Both', label: 'Mangaluru or Udupi' },
];

const SUGGESTED_ROLES = ['Data Analyst', 'QA Engineer', 'Full Stack Developer', 'DevOps Engineer', 'ML Engineer', 'UI Designer'];
const RECENT_LIMIT = 5;
const NO_TITLES = new Set();

export default function SearchPage() {
  const navigate = useNavigate();
  const { searches, setSearches, error: listError, reload } = useSearches();
  const [role, setRole] = useState('');
  const { roles, departments } = useRoles();
  const browseRoles = useRef(null);
  const [searchParams, setSearchParams] = useSearchParams();
  const linkedRole = searchParams.get('role');
  // Related titles ticked for this search, and Gemini's suggestions for a
  // role that is not in the Role Master.
  // Ticks belong to the role they were made for: typing another role starts
  // with none, and going back to the role brings them back.
  const [tickState, setTickState] = useState({ owner: '', titles: new Set() });
  const [suggested, setSuggested] = useState(null);
  const [suggesting, setSuggesting] = useState(false);
  const [suggestError, setSuggestError] = useState('');
  const [workLocation, setWorkLocation] = useState('Mangaluru');
  const [minYears, setMinYears] = useState('0');
  const [profiles, setProfiles] = useState(lastProfileCount);
  const [errors, setErrors] = useState({});
  const [submitError, setSubmitError] = useState('');
  const [starting, setStarting] = useState(false);

  // Roles searched before come first (with the titles they searched), then
  // common ones.
  const roleChips = useMemo(() => {
    const seen = new Map();
    for (const search of searches || []) {
      const name = search.criteria.technical_role.trim();
      const key = name.toLowerCase();
      if (!seen.has(key)) seen.set(key, { name, titles: (search.criteria.search_titles || []).slice(1) });
    }
    for (const name of SUGGESTED_ROLES) {
      if (!seen.has(name.toLowerCase())) seen.set(name.toLowerCase(), { name, titles: [] });
    }
    return [...seen.values()].slice(0, 6);
  }, [searches]);

  const roleKey = role.trim().toLowerCase().replace(/\s+/g, ' ');
  const ticked = tickState.owner === roleKey ? tickState.titles : NO_TITLES;
  const setTicked = (update) => setTickState((current) => {
    const mine = current.owner === roleKey ? current.titles : NO_TITLES;
    return { owner: roleKey, titles: typeof update === 'function' ? update(mine) : update };
  });
  const pickedRole = findRole(roles, role);
  const baseOptions = pickedRole
    ? titleOptions(pickedRole)
    : (suggested?.name.toLowerCase() === role.trim().toLowerCase() ? suggested.titles : []);
  // Titles restored from a recent search stay visible even when the role's
  // list no longer offers them.
  const options = [...baseOptions, ...[...ticked].filter((title) => !baseOptions.includes(title))];
  // Only ticks that belong to what the role field shows now are sent.
  const searchTitles = [role.trim().replace(/\s+/g, ' '), ...options.filter((title) => ticked.has(title))];

  function changeRole(text) {
    setRole(text);
    clearError('role');
  }

  function chooseRole(name, titles = []) {
    setRole(name);
    setTickState({ owner: name.trim().toLowerCase().replace(/\s+/g, ' '), titles: new Set(titles) });
    setSuggestError('');
    clearError('role');
  }

  // "Find candidates" on the Role Master opens /?role=<name>: fill the role
  // in, drop the parameter (so a reload keeps the form), and leave the
  // recruiter on the one field still empty.
  useEffect(() => {
    if (linkedRole === null || !roles) return;
    const picked = findRole(roles, linkedRole);
    if (picked) chooseRole(picked.name);
    else changeRole(linkedRole.trim());
    setSearchParams({}, { replace: true });
    document.getElementById('field-profiles')?.focus();
    // chooseRole and changeRole only set state; run once per link.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [linkedRole, roles]);

  function toggleTitle(title) {
    setTicked((current) => {
      const next = new Set(current);
      if (next.has(title)) next.delete(title);
      else next.add(title);
      return next;
    });
  }

  async function suggest() {
    const name = role.trim().replace(/\s+/g, ' ');
    if (!name) return;
    setSuggesting(true);
    setSuggestError('');
    try {
      setSuggested({ name, titles: await suggestTitles(name) });
    } catch (requestError) {
      setSuggestError(requestError.message);
    } finally {
      setSuggesting(false);
    }
  }

  const clearError = (key) => setErrors((current) => (current[key] ? { ...current, [key]: undefined } : current));
  const profileCount = parseProfileCount(profiles);
  const cost = estimateFetchCost(profileCount, workLocation);

  function validate() {
    const found = {};
    if (!role.trim()) found.role = 'Please enter a role.';
    const years = Number(minYears);
    if (minYears === '' || !Number.isFinite(years) || years < 0 || years > 40) {
      found.minYears = 'Enter 0 to 40 years.';
    }
    if (String(profiles).trim() === '') found.profiles = 'Please enter how many profiles to fetch.';
    else if (profileCount === null) found.profiles = `Enter a whole number from 1 to ${MAX_PROFILES_TO_FETCH}.`;
    return found;
  }

  async function handleSubmit(event) {
    event.preventDefault();
    const found = validate();
    setErrors(found);
    setSubmitError('');
    if (Object.keys(found).length) {
      const first = ['role', 'minYears', 'profiles'].find((key) => found[key]);
      document.getElementById(`field-${first}`)?.focus();
      return;
    }
    setStarting(true);
    try {
      const result = await submitSearch({
        technical_role: searchTitles[0],
        search_titles: searchTitles,
        work_location: workLocation,
        minimum_experience: Number(minYears),
        profiles_to_fetch: profileCount,
      });
      rememberProfileCount(profileCount);
      navigate(`/search/${result.search_id}`);
    } catch (requestError) {
      setSubmitError(requestError.message);
      setStarting(false);
    }
  }

  return (
    <div>
      <header className="page-header">
        <div>
          <h1>Find candidates</h1>
          <p className="page-sub">Pick a role and location. TalentScout finds matching LinkedIn profiles and ranks them by how well they fit.</p>
        </div>
      </header>

      <form className="panel search-form" onSubmit={handleSubmit} noValidate aria-label="New candidate search">
        <div className="search-grid">
          <div className="field field-role">
            <div className="field-label-row">
              <label className="field-label" htmlFor="field-role">Role</label>
              <button
                className="link-button link-button-sm"
                type="button"
                // mousedown: keep focus in the Role box so its list stays open.
                onMouseDown={(event) => event.preventDefault()}
                onClick={() => browseRoles.current?.()}
              >
                Browse all roles
              </button>
            </div>
            <RoleCombobox
              id="field-role"
              value={role}
              roles={roles}
              departments={departments}
              browseRef={browseRoles}
              onType={changeRole}
              onPickRole={(picked) => chooseRole(picked.name)}
              placeholder="Type a role or skill, e.g. Java"
              invalid={Boolean(errors.role)}
              describedBy={errors.role ? 'error-role' : undefined}
            />
            {errors.role && <p className="field-error" id="error-role">{errors.role}</p>}
          </div>

          <div className="field">
            <label className="field-label" htmlFor="field-location">Location</label>
            <select
              id="field-location"
              className="select"
              value={workLocation}
              onChange={(event) => setWorkLocation(event.target.value)}
            >
              {LOCATIONS.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}
            </select>
          </div>

          <div className="field">
            <label className="field-label" htmlFor="field-minYears">Min. years</label>
            <input
              id="field-minYears"
              className="input input-number"
              type="number"
              inputMode="decimal"
              min="0"
              max="40"
              step="0.5"
              value={minYears}
              onChange={(event) => { setMinYears(event.target.value); clearError('minYears'); }}
              aria-invalid={Boolean(errors.minYears)}
              aria-describedby={errors.minYears ? 'error-minYears' : undefined}
            />
            {errors.minYears && <p className="field-error" id="error-minYears">{errors.minYears}</p>}
          </div>

          <div className="field">
            <label className="field-label" htmlFor="field-profiles">Profiles to fetch</label>
            <input
              id="field-profiles"
              className="input input-number"
              type="number"
              inputMode="numeric"
              min="1"
              max={MAX_PROFILES_TO_FETCH}
              step="1"
              placeholder="e.g. 50"
              value={profiles}
              onChange={(event) => { setProfiles(event.target.value); clearError('profiles'); }}
              aria-invalid={Boolean(errors.profiles)}
              aria-describedby={errors.profiles ? 'error-profiles' : 'help-profiles'}
            />
            {errors.profiles ? (
              <p className="field-error" id="error-profiles" role="alert">{errors.profiles}</p>
            ) : (
              <p className="field-help" id="help-profiles">
                {cost != null ? `Est. Apify cost up to ${formatUsd(cost)}` : `New people only, 1–${MAX_PROFILES_TO_FETCH}`}
              </p>
            )}
          </div>

          <button className="button button-primary" type="submit" disabled={starting}>
            {starting ? 'Starting…' : 'Find candidates'}
          </button>
        </div>

        {role.trim() && (
          <div className="title-panel">
            {pickedRole ? (
              options.length > 0 && (
                <>
                  <div className="title-panel-head">
                    <p className="title-panel-label">Also search LinkedIn for</p>
                    <div className="title-panel-links">
                      <button className="link-button" type="button" onClick={() => setTicked(new Set(options))}>Tick all</button>
                      {ticked.size > 0 && (
                        <button className="link-button" type="button" onClick={() => setTicked(new Set())}>Clear</button>
                      )}
                    </div>
                  </div>
                  <TitleChips
                    label={`Related titles for ${pickedRole.name}`}
                    fixed={pickedRole.name}
                    options={options}
                    selected={ticked}
                    onToggle={toggleTitle}
                  />
                </>
              )
            ) : (
              <>
                <div className="title-panel-head">
                  <p className="title-panel-label">
                    {roles ? `“${role.trim()}” isn't in the Role Master.` : 'Loading roles…'}
                  </p>
                  {roles && (
                    <div className="title-panel-links">
                      <button className="link-button" type="button" onClick={suggest} disabled={suggesting}>
                        {suggesting ? 'Asking Gemini…' : 'Suggest related titles'}
                      </button>
                      <Link to="/roles">Open Role Master</Link>
                    </div>
                  )}
                </div>
                {options.length > 0 && (
                  <TitleChips
                    label="Suggested related titles"
                    fixed={role.trim()}
                    options={options}
                    selected={ticked}
                    onToggle={toggleTitle}
                  />
                )}
                {suggested && !baseOptions.length && suggested.name.toLowerCase() === role.trim().toLowerCase() && (
                  <p className="field-help">Gemini found no related titles. The role is searched on its own.</p>
                )}
                {suggestError && <p className="field-error" role="alert">{suggestError}</p>}
              </>
            )}
            {searchTitles.length > 1 && (
              <p className="field-help">
                One search covers {searchTitles.length} titles. Results come in LinkedIn's order, at the same cost per page.
              </p>
            )}
          </div>
        )}

        <div className="role-chips" role="group" aria-label="Suggested roles">
          {roleChips.map(({ name, titles }) => (
            <button
              type="button"
              key={name}
              className="role-chip"
              aria-pressed={role.trim().toLowerCase() === name.toLowerCase()}
              title={titles.length ? `With ${titles.join(', ')}` : undefined}
              onClick={() => chooseRole(name, titles)}
            >
              {name}{titles.length > 0 && <span className="role-chip-extra"> +{titles.length}</span>}
            </button>
          ))}
        </div>
        {submitError && <p className="form-error" role="alert">{submitError}</p>}
      </form>

      <section className="panel section-gap" aria-labelledby="recent-title">
        <div className="panel-header">
          <h2 className="panel-title" id="recent-title">Recent searches</h2>
          {searches?.length > RECENT_LIMIT && <Link to="/history">View all {searches.length}</Link>}
        </div>
        <SearchTable
          searches={searches}
          error={listError}
          onRetry={reload}
          limit={RECENT_LIMIT}
          onDeleted={(id) => setSearches((current) => current.filter((search) => search.search_id !== id))}
          emptyText="Your first search will appear here."
        />
      </section>
    </div>
  );
}

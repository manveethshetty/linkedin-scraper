import { useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { ChipInput, TitleChips } from '../RolePicker.jsx';
import { EmptyState, ErrorState, PlusIcon, SearchIcon, SkeletonRows, Toggle, UndoIcon } from '../components.jsx';
import { createRole, setRoleArchived, suggestTitles, updateRole, useRoles } from '../roles.js';
import { useWorkspace } from '../workspace.jsx';

const MAX_TITLES = 10;

const fold = (text) => String(text || '').trim().toLowerCase();

function matches(role, query) {
  if (!query) return true;
  return (
    fold(role.name).includes(query)
    || role.titles.some((title) => fold(title).includes(query))
    || role.keywords.some((keyword) => keyword.includes(query))
  );
}

/** Add or edit a role: name, department, related titles (with AI help) and keywords. */
function RoleEditor({ role, departments, onSaved, onCancel }) {
  const [name, setName] = useState(role?.name ?? '');
  const [department, setDepartment] = useState(role?.department ?? '');
  const [titles, setTitles] = useState(role?.titles ?? []);
  const [keywords, setKeywords] = useState(role?.keywords ?? []);
  const [suggested, setSuggested] = useState(null);
  const [picked, setPicked] = useState(new Set());
  const [suggesting, setSuggesting] = useState(false);
  const [error, setError] = useState('');
  const [saving, setSaving] = useState(false);
  const prefix = role ? `edit-${role.id}` : 'new-role';
  const fresh = (suggested || []).filter((title) => !titles.some((t) => fold(t) === fold(title)));

  async function suggest() {
    if (!name.trim()) {
      setError('Enter the role name first.');
      return;
    }
    setError('');
    setSuggesting(true);
    try {
      const result = await suggestTitles(name);
      setSuggested(result);
      setPicked(new Set());
    } catch (requestError) {
      setError(requestError.message);
    } finally {
      setSuggesting(false);
    }
  }

  function addPicked() {
    const room = MAX_TITLES - titles.length;
    setTitles([...titles, ...fresh.filter((title) => picked.has(title)).slice(0, Math.max(0, room))]);
    setPicked(new Set());
  }

  async function save(event) {
    event.preventDefault();
    if (!name.trim()) return setError('Enter a role name.');
    if (!department) return setError('Choose a department.');
    setSaving(true);
    setError('');
    try {
      const body = { name, department, titles, keywords };
      const saved = role ? await updateRole(role.id, body) : await createRole(body);
      onSaved(saved);
    } catch (requestError) {
      setError(requestError.message);
      setSaving(false);
    }
  }

  return (
    <form className="role-editor" onSubmit={save} aria-label={role ? `Edit ${role.name}` : 'Add a role'}>
      <div className="role-editor-grid">
        <div className="field">
          <label className="field-label" htmlFor={`${prefix}-name`}>Role name</label>
          <input
            id={`${prefix}-name`}
            className="input"
            value={name}
            maxLength={100}
            placeholder="Agentic AI Engineer"
            autoFocus
            onChange={(event) => setName(event.target.value)}
          />
        </div>
        <div className="field">
          <label className="field-label" htmlFor={`${prefix}-department`}>Department</label>
          <select
            id={`${prefix}-department`}
            className="select"
            value={department}
            onChange={(event) => setDepartment(event.target.value)}
          >
            <option value="" disabled>Choose a department</option>
            {departments.map((item) => <option key={item} value={item}>{item}</option>)}
          </select>
        </div>
      </div>

      <div className="field">
        <div className="field-label-row">
          <label className="field-label" htmlFor={`${prefix}-titles`}>Related LinkedIn titles</label>
          <button className="link-button" type="button" onClick={suggest} disabled={suggesting}>
            {suggesting ? 'Asking Gemini…' : 'Suggest with AI'}
          </button>
        </div>
        <ChipInput
          id={`${prefix}-titles`}
          values={titles}
          onChange={setTitles}
          max={MAX_TITLES}
          placeholder="Type a title and press Enter"
          describedBy={`${prefix}-titles-help`}
        />
        <p className="field-help" id={`${prefix}-titles-help`}>
          Titles people in this job write on LinkedIn. Recruiters can tick them to search with the role. At most {MAX_TITLES}.
        </p>
        {suggested && (
          <div className="suggest-box">
            {fresh.length ? (
              <>
                <p className="suggest-label">Gemini suggests. Tick the ones to add.</p>
                <TitleChips
                  label="Suggested titles"
                  options={fresh}
                  selected={picked}
                  onToggle={(title) => {
                    const next = new Set(picked);
                    if (next.has(title)) next.delete(title);
                    else next.add(title);
                    setPicked(next);
                  }}
                />
                <div className="suggest-actions">
                  <button className="button button-secondary button-sm" type="button" disabled={!picked.size} onClick={addPicked}>
                    Add {picked.size || ''} ticked
                  </button>
                  <button className="link-button" type="button" onClick={() => setPicked(new Set(fresh))}>Tick all</button>
                </div>
              </>
            ) : (
              <p className="suggest-label">No new titles to suggest.</p>
            )}
          </div>
        )}
      </div>

      <div className="field">
        <label className="field-label" htmlFor={`${prefix}-keywords`}>Keywords</label>
        <ChipInput
          id={`${prefix}-keywords`}
          values={keywords}
          onChange={setKeywords}
          max={20}
          placeholder="spring boot, selenium"
          describedBy={`${prefix}-keywords-help`}
        />
        <p className="field-help" id={`${prefix}-keywords-help`}>
          Help recruiters find this role when they type a skill. Not sent to LinkedIn.
        </p>
      </div>

      {error && <p className="form-error" role="alert">{error}</p>}
      <div className="role-editor-actions">
        <button className="button button-secondary button-sm" type="button" onClick={onCancel}>Cancel</button>
        <button className="button button-primary button-sm" type="submit" disabled={saving}>
          {saving ? 'Saving…' : role ? 'Save changes' : 'Add role'}
        </button>
      </div>
    </form>
  );
}

function RoleRow({ role, onEdit, onArchive, busy }) {
  return (
    <li className={`role-row${role.archived ? ' is-archived' : ''}`}>
      <div className="role-row-main">
        <div className="role-row-name">
          <span className="role-name">{role.name}</span>
          {role.archived && <span className="badge badge-none">Archived</span>}
        </div>
        {role.titles.length > 0 ? (
          <ul className="chips" aria-label={`Related titles for ${role.name}`}>
            {role.titles.map((title) => <li key={title} className="chip">{title}</li>)}
          </ul>
        ) : (
          <p className="muted">No related titles yet.</p>
        )}
        {role.related.length > 0 && (
          <p className="role-related">Related roles: {role.related.join(', ')}</p>
        )}
      </div>
      <div className="role-row-actions">
        {!role.archived && (
          <>
            <Link
              className="button button-primary button-sm"
              to={`/?role=${encodeURIComponent(role.name)}`}
              aria-label={`Find candidates for ${role.name}`}
            >
              <SearchIcon className="icon icon-sm" />Find candidates
            </Link>
            <button className="button button-secondary button-sm" type="button" onClick={onEdit}>Edit</button>
          </>
        )}
        <button
          className="button button-secondary button-sm"
          type="button"
          disabled={busy}
          onClick={onArchive}
        >
          {role.archived ? <><UndoIcon className="icon icon-sm" />Restore</> : 'Archive'}
        </button>
      </div>
    </li>
  );
}

export default function RoleMaster() {
  const [showArchived, setShowArchived] = useState(false);
  const { roles, departments, activeCount, archivedCount, error, reload } = useRoles({ includeArchived: showArchived });
  const { refresh } = useWorkspace();
  const [query, setQuery] = useState('');
  const [department, setDepartment] = useState('');
  const [editing, setEditing] = useState(null);
  const [busy, setBusy] = useState(null);
  const [notice, setNotice] = useState('');

  const groups = useMemo(() => {
    if (!roles) return [];
    const needle = fold(query);
    const shown = roles.filter((role) => (!department || role.department === department) && matches(role, needle));
    return departments
      .map((name) => ({ name, roles: shown.filter((role) => role.department === name) }))
      .filter((group) => group.roles.length);
  }, [roles, departments, query, department]);
  const shownCount = groups.reduce((total, group) => total + group.roles.length, 0);

  async function afterChange(message) {
    setNotice(message);
    await reload();
    refresh();
  }

  async function toggleArchive(role) {
    setBusy(role.id);
    try {
      await setRoleArchived(role.id, !role.archived);
      await afterChange(role.archived ? `${role.name} restored.` : `${role.name} archived. Restore it from Show archived.`);
    } catch (requestError) {
      setNotice(requestError.message);
    } finally {
      setBusy(null);
    }
  }

  return (
    <div>
      <header className="page-header">
        <div>
          <h1>Role Master</h1>
          <p className="page-sub">
            The roles recruiters pick on the Search page. Each one lists related LinkedIn titles that can be searched with it. Click Find candidates to search for a role.
          </p>
        </div>
        {editing !== 'new' && (
          <button className="button button-primary" type="button" onClick={() => { setEditing('new'); setNotice(''); }}>
            <PlusIcon className="icon icon-sm" />Add role
          </button>
        )}
      </header>

      {editing === 'new' && (
        <section className="panel panel-pad section-bottom" aria-label="Add a role">
          <RoleEditor
            departments={departments}
            onCancel={() => setEditing(null)}
            onSaved={(saved) => {
              setEditing(null);
              afterChange(`${saved.name} added.`);
            }}
          />
        </section>
      )}

      <section className="panel" aria-label="Roles">
        <div className="toolbar">
          <div className="role-toolbar-filters">
            <div className="input-icon">
              <SearchIcon className="icon icon-sm" />
              <input
                className="input"
                type="search"
                aria-label="Find a role"
                placeholder="Find a role, title or skill"
                value={query}
                onChange={(event) => { setQuery(event.target.value); setNotice(''); }}
              />
            </div>
            <select
              className="select"
              aria-label="Department"
              value={department}
              onChange={(event) => { setDepartment(event.target.value); setNotice(''); }}
            >
              <option value="">All departments</option>
              {departments.map((name) => <option key={name} value={name}>{name}</option>)}
            </select>
          </div>
          <Toggle checked={showArchived} onChange={setShowArchived}>
            Show archived{archivedCount ? ` (${archivedCount})` : ''}
          </Toggle>
        </div>
        {roles && (
          <p className="toolbar-count" aria-live="polite">
            {notice || `${shownCount} of ${activeCount} roles${showArchived && archivedCount ? `, plus ${archivedCount} archived` : ''}`}
          </p>
        )}

        {error ? (
          <ErrorState message={error} onRetry={reload} />
        ) : !roles ? (
          <SkeletonRows rows={6} columns={2} />
        ) : !groups.length ? (
          <EmptyState title="No roles match">
            Try another word, or add the role with Add role.
          </EmptyState>
        ) : (
          groups.map((group) => (
            <section key={group.name} className="role-group" aria-labelledby={`dept-${group.name}`}>
              <h2 className="role-group-title" id={`dept-${group.name}`}>
                {group.name} <span className="muted">{group.roles.length}</span>
              </h2>
              <ul className="role-list">
                {group.roles.map((role) => (editing === role.id ? (
                  <li key={role.id} className="role-row is-editing">
                    <RoleEditor
                      role={role}
                      departments={departments}
                      onCancel={() => setEditing(null)}
                      onSaved={(saved) => {
                        setEditing(null);
                        afterChange(`${saved.name} saved.`);
                      }}
                    />
                  </li>
                ) : (
                  <RoleRow
                    key={role.id}
                    role={role}
                    busy={busy === role.id}
                    onEdit={() => { setEditing(role.id); setNotice(''); }}
                    onArchive={() => toggleArchive(role)}
                  />
                )))}
              </ul>
            </section>
          ))
        )}
      </section>
    </div>
  );
}

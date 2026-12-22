import { useEffect, useId, useImperativeHandle, useMemo, useRef, useState } from 'react';
import { CheckIcon, PlusIcon, XIcon } from './components.jsx';
import { groupRoles, matchRoles } from './roles.js';

const titleCount = (role) => {
  const count = role.titles.length;
  return count ? `${count} related title${count === 1 ? '' : 's'}` : 'No related titles';
};

/**
 * Role field: type to find a Role Master role by name, related title or
 * keyword. With nothing typed, or after browseRef.current() (the Browse all
 * roles button), it lists every role by department, so nobody has to know
 * a name. Picking one calls onPickRole; anything typed can still be used as
 * it is (recruiters may search a role that is not in the list).
 */
export function RoleCombobox({ id, value, onType, onPickRole, roles, departments, browseRef, invalid, describedBy, placeholder }) {
  const [open, setOpen] = useState(false);
  const [browsing, setBrowsing] = useState(false);
  const [active, setActive] = useState(-1);
  const listId = useId();
  const inputRef = useRef(null);
  const groups = useMemo(() => groupRoles(roles, departments), [roles, departments]);
  const browse = browsing || !value.trim();
  // One flat list of options for the keyboard; headings are only drawn.
  const matches = !open ? [] : browse
    ? groups.flatMap((group) => group.roles.map((role) => ({ role, reason: '' })))
    : matchRoles(roles, value);

  useImperativeHandle(browseRef, () => () => {
    setBrowsing(true);
    setOpen(true);
    setActive(-1);
    inputRef.current?.focus();
  }, []);

  function close() {
    setOpen(false);
    setBrowsing(false);
    setActive(-1);
  }

  function pick(match) {
    onPickRole(match.role);
    close();
  }

  function renderOption(match, index) {
    return (
      <li
        key={match.role.id}
        id={`${listId}-${index}`}
        role="option"
        aria-selected={index === active}
        className={`combo-option${index === active ? ' is-active' : ''}`}
        // mousedown, not click: the input's blur would close the list first.
        onMouseDown={(event) => {
          event.preventDefault();
          pick(match);
        }}
        onMouseEnter={() => setActive(index)}
      >
        <span className="combo-name">{match.role.name}</span>
        <span className="combo-meta">
          {browse ? titleCount(match.role) : `${match.reason ? `matches “${match.reason}” · ` : ''}${match.role.department}`}
        </span>
      </li>
    );
  }

  function onKeyDown(event) {
    if (event.key === 'ArrowDown') {
      event.preventDefault();
      setOpen(true);
      setActive((index) => Math.min(matches.length - 1, index + 1));
    } else if (event.key === 'ArrowUp') {
      event.preventDefault();
      setActive((index) => Math.max(-1, index - 1));
    } else if (event.key === 'Enter' && open && active >= 0 && matches[active]) {
      event.preventDefault();
      pick(matches[active]);
    } else if (event.key === 'Escape' && open) {
      event.preventDefault();
      close();
    }
  }

  // Keep the keyboard's option in view in the long browse list.
  useEffect(() => {
    if (active >= 0) document.getElementById(`${listId}-${active}`)?.scrollIntoView({ block: 'nearest' });
  }, [active, listId]);

  const showList = open && matches.length > 0;
  let index = 0;
  return (
    <div className="combo">
      <input
        ref={inputRef}
        id={id}
        className="input"
        role="combobox"
        aria-expanded={showList}
        aria-controls={listId}
        aria-autocomplete="list"
        aria-activedescendant={showList && active >= 0 ? `${listId}-${active}` : undefined}
        aria-invalid={invalid || undefined}
        aria-describedby={describedBy}
        autoComplete="off"
        placeholder={placeholder}
        value={value}
        onChange={(event) => {
          onType(event.target.value);
          setBrowsing(false);
          setOpen(true);
          setActive(-1);
        }}
        onFocus={() => setOpen(true)}
        onClick={() => setOpen(true)}
        onBlur={close}
        onKeyDown={onKeyDown}
      />
      {showList && (
        <ul
          className={`combo-list${browse ? ' is-browsing' : ''}`}
          id={listId}
          role="listbox"
          aria-label={browse ? 'All roles in the Role Master' : 'Roles from the Role Master'}
        >
          {browse
            ? groups.map((group) => (
              <li key={group.department} role="presentation" className="combo-section">
                <div className="combo-group" role="presentation">{group.department}</div>
                <ul role="presentation" className="combo-section-list">
                  {group.roles.map((role) => renderOption({ role, reason: '' }, index++))}
                </ul>
              </li>
            ))
            : matches.map((match, i) => renderOption(match, i))}
        </ul>
      )}
    </div>
  );
}

/**
 * Tickable title chips. `fixed` is always searched and cannot be unticked.
 */
export function TitleChips({ fixed, options, selected, onToggle, label }) {
  return (
    <div className="title-chips" role="group" aria-label={label}>
      {fixed && (
        <span className="title-chip is-checked is-fixed" title="The role itself is always searched">
          <CheckIcon className="icon icon-xs" />
          {fixed}
        </span>
      )}
      {options.map((title) => {
        const checked = selected.has(title);
        return (
          <label key={title} className={`title-chip${checked ? ' is-checked' : ''}`}>
            <input
              type="checkbox"
              className="visually-hidden"
              checked={checked}
              onChange={() => onToggle(title)}
            />
            {checked ? <CheckIcon className="icon icon-xs" /> : <PlusIcon className="icon icon-xs" />}
            {title}
          </label>
        );
      })}
    </div>
  );
}

/** A list of short texts edited as chips: type and press Enter, × removes. */
export function ChipInput({ id, values, onChange, placeholder, max, describedBy }) {
  const [text, setText] = useState('');
  const full = max != null && values.length >= max;

  /** Add typed pieces, skipping blanks and repeats (case-insensitive). */
  function add(...pieces) {
    const next = [...values];
    for (const raw of pieces) {
      const value = raw.trim().replace(/\s+/g, ' ');
      if (!value || (max != null && next.length >= max)) continue;
      if (!next.some((existing) => existing.toLowerCase() === value.toLowerCase())) next.push(value);
    }
    if (next.length !== values.length) onChange(next);
    setText('');
  }

  return (
    <div className="chip-input">
      {values.map((value) => (
        <span key={value} className="chip-input-item">
          {value}
          <button
            type="button"
            className="chip-remove"
            aria-label={`Remove ${value}`}
            onClick={() => onChange(values.filter((item) => item !== value))}
          >
            <XIcon className="icon icon-xs" />
          </button>
        </span>
      ))}
      <input
        id={id}
        className="chip-input-field"
        value={text}
        placeholder={full ? `At most ${max}` : placeholder}
        disabled={full}
        aria-describedby={describedBy}
        onChange={(event) => {
          const typed = event.target.value;
          if (!typed.includes(',')) {
            setText(typed);
            return;
          }
          const pieces = typed.split(',');
          const rest = pieces.pop();
          add(...pieces);
          setText(rest);
        }}
        onKeyDown={(event) => {
          if (event.key === 'Enter') {
            event.preventDefault();
            add(text);
          } else if (event.key === 'Backspace' && !text && values.length) {
            onChange(values.slice(0, -1));
          }
        }}
        onBlur={() => add(text)}
      />
    </div>
  );
}

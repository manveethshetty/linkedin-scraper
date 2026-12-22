import { useEffect, useRef, useState } from 'react';
import { scoreTone } from './format.js';

/* ---------- Icons (line icons, decorative unless labelled) ---------- */

function Icon({ children, className = 'icon', size }) {
  return (
    <svg
      className={className}
      viewBox="0 0 24 24"
      width={size}
      height={size}
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      {children}
    </svg>
  );
}

export const SearchIcon = (p) => <Icon {...p}><circle cx="11" cy="11" r="7" /><path d="m20 20-3.5-3.5" /></Icon>;
export const ArrowLeftIcon = (p) => <Icon {...p}><path d="M19 12H5m6-6-6 6 6 6" /></Icon>;
export const RefreshIcon = (p) => <Icon {...p}><path d="M20 11a8 8 0 0 0-14.9-3.5M4 4v4h4M4 13a8 8 0 0 0 14.9 3.5M20 20v-4h-4" /></Icon>;
export const UsersIcon = (p) => <Icon {...p}><circle cx="9" cy="8" r="3.5" /><path d="M2.5 20a6.5 6.5 0 0 1 13 0M16 4.6a3.5 3.5 0 0 1 0 6.8M18.5 14.2A6.5 6.5 0 0 1 21.5 20" /></Icon>;
export const HistoryIcon = (p) => <Icon {...p}><path d="M3 12a9 9 0 1 0 3-6.7L3 8" /><path d="M3 3v5h5M12 7v5l3 2" /></Icon>;
export const CheckIcon = (p) => <Icon {...p}><path d="m5 12.5 4.5 4.5L19 7.5" /></Icon>;
export const AlertIcon = (p) => <Icon {...p}><path d="M12 3 2.5 20h19L12 3Z" /><path d="M12 10v4M12 17.2v.1" /></Icon>;
export const TagIcon = (p) => <Icon {...p}><path d="M3 12V4a1 1 0 0 1 1-1h8l9 9-9 9-9-9Z" /><circle cx="7.5" cy="7.5" r="1.5" /></Icon>;
export const BanIcon = (p) => <Icon {...p}><circle cx="12" cy="12" r="9" /><path d="m5.6 5.6 12.8 12.8" /></Icon>;
export const UndoIcon = (p) => <Icon {...p}><path d="M9 14 4 9l5-5" /><path d="M4 9h10.5a5.5 5.5 0 0 1 0 11H11" /></Icon>;
export const XIcon = (p) => <Icon {...p}><path d="M18 6 6 18M6 6l12 12" /></Icon>;
export const PlusIcon = (p) => <Icon {...p}><path d="M12 5v14M5 12h14" /></Icon>;
export const ChevronDownIcon = (p) => <Icon {...p}><path d="m6 9 6 6 6-6" /></Icon>;
export const ExternalIcon = (p) => <Icon {...p}><path d="M14 4h6v6M20 4l-9 9M10 6H5v13h13v-5" /></Icon>;
export const BriefcaseIcon = (p) => <Icon {...p}><rect x="3" y="7" width="18" height="13" rx="2" /><path d="M9 7V5a2 2 0 0 1 2-2h2a2 2 0 0 1 2 2v2M3 13h18" /></Icon>;
export const TrashIcon = (p) => <Icon {...p}><path d="M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3" /></Icon>;

/* ---------- Run status ---------- */

const STATUS_LABELS = {
  queued: 'Queued',
  running: 'Running',
  completed: 'Completed',
  failed: 'Failed',
  verification_required: 'Stopped',
};

/** Coloured badge for a search run: Completed, Failed, Running, Queued. */
export function StatusBadge({ status }) {
  if (!status) return <span className="badge badge-none">Not run</span>;
  return (
    <span className={`badge badge-${status}`}>
      {(status === 'running' || status === 'queued') && <span className="badge-dot" aria-hidden="true" />}
      {status === 'completed' && <CheckIcon className="icon icon-xs" />}
      {status === 'failed' && <XIcon className="icon icon-xs" />}
      {STATUS_LABELS[status] || status}
    </span>
  );
}

/* ---------- Scores ---------- */

const RECOMMENDATIONS = [
  [80, 'Highly recommended'],
  [60, 'Recommended'],
  [40, 'Consider'],
  [0, 'Low match'],
];

export function recommendationText(score) {
  if (score == null) return '';
  return RECOMMENDATIONS.find(([floor]) => score >= floor)[1];
}

/** A number with a thin bar under or beside it; colour follows the score band. */
export function ScoreBar({ score, label, caption, size = 'md' }) {
  const value = Math.max(0, Math.min(100, score ?? 0));
  return (
    <div className={`score-bar score-bar-${size} tone-${scoreTone(score)}`}>
      <div className="score-bar-head">
        <strong>{score ?? '–'}</strong>
        {caption && <span className="score-bar-caption">{caption}</span>}
      </div>
      <span className="score-bar-track" aria-hidden="true">
        <span className="score-bar-fill" style={{ width: `${value}%` }} />
      </span>
      {label && <span className="visually-hidden">{label}</span>}
    </div>
  );
}

const PARTS = [
  ['role_match', 'Role fit', '50%'],
  ['experience_match', 'Experience', '35%'],
  ['location_match', 'Location', '15%'],
];

/** "3.2 of 4 yrs" under the experience row when someone is below the minimum. */
function experienceNote(candidate) {
  const minimum = candidate.minimum_experience;
  if (minimum == null || minimum <= 0 || candidate.experience_match >= 100) return '';
  const years = candidate.total_experience_years;
  if (years == null) return 'Years not stated';
  return `${Math.round(years * 10) / 10} of ${minimum} yrs`;
}

/** Role / experience / location rows; the weights match the backend formula. */
export function ScoreBreakdown({ candidate }) {
  return (
    <dl className="breakdown">
      {PARTS.map(([key, label, weight]) => {
        const value = candidate[key];
        const note = key === 'experience_match' ? experienceNote(candidate) : '';
        return (
          <div className="breakdown-row" key={key}>
            <dt>
              {label} <span className="muted">· {weight}</span>
            </dt>
            <dd className={`tone-${scoreTone(value)}`}>
              <span className="score-bar-track" aria-hidden="true">
                <span className="score-bar-fill" style={{ width: `${value ?? 0}%` }} />
              </span>
              <span className="breakdown-value">{value ?? '–'}</span>
            </dd>
            {note && <dd className="breakdown-note">{note}</dd>}
          </div>
        );
      })}
    </dl>
  );
}

export function SkillChips({ skills, limit }) {
  if (!skills?.length) return null;
  const shown = limit ? skills.slice(0, limit) : skills;
  const hidden = skills.length - shown.length;
  return (
    <ul className="chips" aria-label="Skills">
      {shown.map((skill) => <li className="chip" key={skill}>{skill}</li>)}
      {hidden > 0 && <li className="chip chip-more">+{hidden} more</li>}
    </ul>
  );
}

/* ---------- People ---------- */

export function Avatar({ initials, size = 'md' }) {
  return <span className={`avatar avatar-${size}`} aria-hidden="true">{initials}</span>;
}

/** Small status flags shown under a candidate's name. */
export function CandidateFlags({ candidate }) {
  const flags = [];
  if (candidate.rejected) flags.push(['flag-danger', 'Rejected']);
  if (candidate.job_hopper) {
    flags.push(['flag-warn', `Job hopper · avg ${candidate.avg_tenure_months} mo`]);
  }
  if (candidate.currently_employed === false) flags.push(['', 'Not employed']);
  const tags = candidate.tags || [];
  if (!flags.length && !tags.length) return null;
  return (
    <ul className="flags">
      {flags.map(([tone, text]) => <li key={text} className={`flag ${tone}`}>{text}</li>)}
      {tags.map((tag) => (
        <li key={tag.id} className="flag flag-tag"><TagIcon className="icon icon-xs" /> {tag.name}</li>
      ))}
    </ul>
  );
}

/* ---------- States ---------- */

export function ErrorState({ message, onRetry }) {
  return (
    <div className="state state-error" role="alert">
      <AlertIcon className="icon state-icon" />
      <div>
        <p className="state-title">Something went wrong</p>
        <p>{message}</p>
      </div>
      {onRetry && (
        <button className="button button-secondary" type="button" onClick={onRetry}>
          Try again
        </button>
      )}
    </div>
  );
}

export function EmptyState({ title, children, action }) {
  return (
    <div className="state state-empty">
      <p className="state-title">{title}</p>
      {children && <p>{children}</p>}
      {action}
    </div>
  );
}

export function SkeletonRows({ rows = 5, columns = 5 }) {
  return (
    <div className="skeleton-rows" aria-hidden="true">
      {Array.from({ length: rows }, (_, row) => (
        <div className="skeleton-row" key={row}>
          {Array.from({ length: columns }, (_, column) => (
            <span key={column} className="skeleton" style={{ width: column === 0 ? '34%' : `${12 + ((row + column) % 3) * 4}%` }} />
          ))}
        </div>
      ))}
    </div>
  );
}

/* ---------- Time ---------- */

/** Re-renders every second while `active`, for live timers. */
export function useNow(active) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!active) return undefined;
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [active]);
  return now;
}

/* ---------- Controls ---------- */

export function Toggle({ checked, onChange, children }) {
  return (
    <label className="toggle">
      <input type="checkbox" checked={checked} onChange={(event) => onChange(event.target.checked)} />
      <span className="toggle-track" aria-hidden="true" />
      <span>{children}</span>
    </label>
  );
}

// When an outside click closes a popover, that same click must not also
// open the table row under it.
let lastOutsideDismiss = 0;

/** Whether a click on a table row should open it. */
export function shouldOpenRow(event) {
  if (Date.now() - lastOutsideDismiss < 500) return false;
  return !event.target.closest('a, button, input, select, label, .popover');
}

/** Open/close state for a small popover: closes on Escape or a click outside. */
export function usePopover() {
  const [open, setOpen] = useState(false);
  const ref = useRef(null);
  useEffect(() => {
    if (!open) return undefined;
    function onPointer(event) {
      if (ref.current && !ref.current.contains(event.target)) {
        lastOutsideDismiss = Date.now();
        setOpen(false);
      }
    }
    function onKey(event) {
      if (event.key === 'Escape') {
        setOpen(false);
        ref.current?.querySelector('button')?.focus();
      }
    }
    document.addEventListener('mousedown', onPointer);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', onPointer);
      document.removeEventListener('keydown', onKey);
    };
  }, [open]);
  return { open, setOpen, ref };
}

/** A filter button that opens a panel; shows its current value when set. */
export function FilterButton({ label, value, children, align = 'left', isSet = Boolean(value) }) {
  const { open, setOpen, ref } = usePopover();
  return (
    <div className="popover-anchor" ref={ref}>
      <button
        type="button"
        className={`filter-button${isSet ? ' is-set' : ''}`}
        aria-expanded={open}
        onClick={() => setOpen(!open)}
      >
        <span>{label}</span>
        {value && <span className="filter-value">{value}</span>}
        <ChevronDownIcon className="icon icon-xs" />
      </button>
      {open && (
        <div className={`popover popover-${align}`} role="dialog" aria-label={label}>
          {typeof children === 'function' ? children(() => setOpen(false)) : children}
        </div>
      )}
    </div>
  );
}

/** Red bin button that asks for confirmation before deleting. */
export function DeleteButton({ label, confirmText, confirmLabel = 'Delete', onConfirm, disabled, disabledReason }) {
  const { open, setOpen, ref } = usePopover();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  function close() {
    setOpen(false);
    setError('');
  }

  async function confirm() {
    setBusy(true);
    setError('');
    try {
      await onConfirm();
      close();
    } catch (requestError) {
      setError(requestError.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="popover-anchor" ref={ref}>
      <button
        type="button"
        className="icon-button icon-button-danger"
        aria-label={disabled && disabledReason ? `${label}. ${disabledReason}` : label}
        title={disabled ? disabledReason : label}
        aria-expanded={open}
        disabled={disabled}
        onClick={() => (open ? close() : setOpen(true))}
      >
        <TrashIcon className="icon icon-sm" />
      </button>
      {open && (
        <div className="popover popover-right" role="dialog" aria-label={label}>
          <div className="confirm">
            <p className="popover-title">{confirmText}</p>
            <div className="confirm-actions">
              <button type="button" className="button button-secondary button-sm" onClick={close} disabled={busy} autoFocus>
                Cancel
              </button>
              <button type="button" className="button button-danger button-sm" onClick={confirm} disabled={busy}>
                {busy ? 'Deleting…' : confirmLabel}
              </button>
            </div>
            {error && <p className="field-error" role="alert">{error}</p>}
          </div>
        </div>
      )}
    </div>
  );
}

/**
 * Pick an existing tag or create one by typing a new name. `onApply` gets
 * the tag ({id, name}) or, for a new name, {name} only.
 */
export function TagPicker({ tags, onApply, label = 'Add tag', className = 'button button-tag button-sm' }) {
  const { open, setOpen, ref } = usePopover();
  const [text, setText] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const query = text.trim().replace(/\s+/g, ' ');
  const lower = query.toLowerCase();
  const matches = tags.filter((tag) => tag.name.toLowerCase().includes(lower));
  const exists = tags.some((tag) => tag.name.toLowerCase() === lower);

  async function apply(tag) {
    setBusy(true);
    setError('');
    try {
      await onApply(tag);
      setOpen(false);
      setText('');
    } catch (requestError) {
      setError(requestError.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="popover-anchor" ref={ref}>
      <button className={className} type="button" aria-expanded={open} onClick={() => setOpen(!open)}>
        <TagIcon className="icon icon-sm" /> {label}
      </button>
      {open && (
        <div className="popover" role="dialog" aria-label="Choose a tag">
          <form
            onSubmit={(event) => {
              event.preventDefault();
              if (!query) return;
              const match = tags.find((tag) => tag.name.toLowerCase() === lower);
              apply(match || { name: query });
            }}
          >
            <label className="visually-hidden" htmlFor="tag-name">Tag name</label>
            <input
              id="tag-name"
              className="input"
              autoFocus
              maxLength={60}
              placeholder="Tag name, e.g. December 2026"
              value={text}
              onChange={(event) => setText(event.target.value)}
            />
          </form>
          <ul className="menu-list">
            {query && !exists && (
              <li>
                <button type="button" className="menu-item" disabled={busy} onClick={() => apply({ name: query })}>
                  <PlusIcon className="icon icon-sm" /> Create “{query}”
                </button>
              </li>
            )}
            {matches.map((tag) => (
              <li key={tag.id}>
                <button type="button" className="menu-item" disabled={busy} onClick={() => apply(tag)}>
                  <TagIcon className="icon icon-sm" /> {tag.name}
                  {tag.count != null && <span className="menu-count">{tag.count}</span>}
                </button>
              </li>
            ))}
            {!query && !tags.length && <li className="popover-help">Type a name to create the first tag.</li>}
          </ul>
          {error && <p className="field-error" role="alert">{error}</p>}
        </div>
      )}
    </div>
  );
}

/** Reject with an optional reason. */
export function RejectButton({ count = 1, onReject, className = 'button button-reject button-sm' }) {
  const { open, setOpen, ref } = usePopover();
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  async function confirm(event) {
    event.preventDefault();
    setBusy(true);
    setError('');
    try {
      await onReject(reason.trim());
      setOpen(false);
      setReason('');
    } catch (requestError) {
      setError(requestError.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="popover-anchor" ref={ref}>
      <button className={className} type="button" aria-expanded={open} onClick={() => setOpen(!open)}>
        <BanIcon className="icon icon-sm" /> Reject
      </button>
      {open && (
        <form className="popover" role="dialog" aria-label="Reject candidates" onSubmit={confirm}>
          <p className="popover-title">
            Reject {count === 1 ? 'this candidate' : `${count} candidates`}?
          </p>
          <p className="popover-help">They stay in the database, hidden from lists until restored.</p>
          <label className="visually-hidden" htmlFor="reject-reason">Reason (optional)</label>
          <input
            id="reject-reason"
            className="input"
            autoFocus
            maxLength={300}
            placeholder="Reason (optional)"
            value={reason}
            onChange={(event) => setReason(event.target.value)}
          />
          <button className="button button-danger" type="submit" disabled={busy}>
            {busy ? 'Rejecting…' : count === 1 ? 'Reject' : `Reject ${count}`}
          </button>
          {error && <p className="field-error" role="alert">{error}</p>}
        </form>
      )}
    </div>
  );
}

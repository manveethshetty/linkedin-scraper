import { useEffect, useState } from 'react';
import { scoreTone } from './format.js';

/* ---------- Icons (Lucide-style strokes, decorative unless labelled) ---------- */

function Icon({ children, className = 'icon', size }) {
  return (
    <svg
      className={className}
      viewBox="0 0 24 24"
      width={size}
      height={size}
      fill="none"
      stroke="currentColor"
      strokeWidth="1.9"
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
export const ArrowRightIcon = (p) => <Icon {...p}><path d="M5 12h14m-6-6 6 6-6 6" /></Icon>;
export const RefreshIcon = (p) => <Icon {...p}><path d="M20 11a8 8 0 0 0-14.9-3.5M4 4v4h4M4 13a8 8 0 0 0 14.9 3.5M20 20v-4h-4" /></Icon>;
export const ExternalIcon = (p) => <Icon {...p}><path d="M14 4h6v6M20 4l-9 9M10 6H5v13h13v-5" /></Icon>;
export const MapPinIcon = (p) => <Icon {...p}><path d="M12 21s-7-6.2-7-11.5a7 7 0 0 1 14 0C19 14.8 12 21 12 21Z" /><circle cx="12" cy="9.5" r="2.5" /></Icon>;
export const BriefcaseIcon = (p) => <Icon {...p}><rect x="3" y="7" width="18" height="13" rx="2" /><path d="M8 7V5a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2M3 13h18" /></Icon>;
export const BuildingIcon = (p) => <Icon {...p}><path d="M4 21V5a2 2 0 0 1 2-2h8a2 2 0 0 1 2 2v16M16 9h2a2 2 0 0 1 2 2v10M8 7h4M8 11h4M8 15h4M3 21h18" /></Icon>;
export const SparklesIcon = (p) => <Icon {...p}><path d="M12 3l1.8 4.7L18.5 9.5l-4.7 1.8L12 16l-1.8-4.7L5.5 9.5l4.7-1.8L12 3ZM19 15l.8 2.2L22 18l-2.2.8L19 21l-.8-2.2L16 18l2.2-.8L19 15ZM5 16l.6 1.4L7 18l-1.4.6L5 20l-.6-1.4L3 18l1.4-.6L5 16Z" /></Icon>;
export const RadarIcon = (p) => <Icon {...p}><path d="M19.07 4.93A10 10 0 1 0 22 12" /><path d="M16.24 7.76A6 6 0 1 0 18 12" /><circle cx="12" cy="12" r="2" /><path d="m13.4 10.6 5.6-5.6" /></Icon>;
export const UsersIcon = (p) => <Icon {...p}><circle cx="9" cy="8" r="3.5" /><path d="M2.5 20a6.5 6.5 0 0 1 13 0M16 4.6a3.5 3.5 0 0 1 0 6.8M18.5 14.2A6.5 6.5 0 0 1 21.5 20" /></Icon>;
export const UserPlusIcon = (p) => <Icon {...p}><circle cx="9" cy="8" r="3.5" /><path d="M2.5 20a6.5 6.5 0 0 1 13 0M19 8v6M16 11h6" /></Icon>;
export const CheckIcon = (p) => <Icon {...p}><path d="m5 12.5 4.5 4.5L19 7.5" /></Icon>;
export const CheckCircleIcon = (p) => <Icon {...p}><circle cx="12" cy="12" r="9" /><path d="m8 12.3 2.7 2.7L16 9.6" /></Icon>;
export const AlertIcon = (p) => <Icon {...p}><path d="M12 3 2.5 20h19L12 3Z" /><path d="M12 10v4M12 17.2v.1" /></Icon>;
export const ClockIcon = (p) => <Icon {...p}><circle cx="12" cy="12" r="9" /><path d="M12 7v5l3 2" /></Icon>;
export const LayersIcon = (p) => <Icon {...p}><path d="m12 3 9 5-9 5-9-5 9-5Z" /><path d="m3 13 9 5 9-5" /></Icon>;
export const TargetIcon = (p) => <Icon {...p}><circle cx="12" cy="12" r="9" /><circle cx="12" cy="12" r="5" /><circle cx="12" cy="12" r="1" /></Icon>;
export const MinusIcon = (p) => <Icon {...p}><path d="M5 12h14" /></Icon>;
export const PlusIcon = (p) => <Icon {...p}><path d="M12 5v14M5 12h14" /></Icon>;
export const ShieldIcon = (p) => <Icon {...p}><path d="M12 3 4.5 6v5.5c0 4.6 3.2 8.4 7.5 9.5 4.3-1.1 7.5-4.9 7.5-9.5V6L12 3Z" /><path d="m9 12 2.2 2.2L15.5 10" /></Icon>;
export const LinkedinIcon = (p) => <Icon {...p}><rect x="3" y="3" width="18" height="18" rx="3" /><path d="M8 10.5V17M8 7.2v.1M12 17v-3.8a2.2 2.2 0 0 1 4.4 0V17M12 10.5V17" /></Icon>;

export function BrandMark() {
  return (
    <svg className="brand-mark" viewBox="0 0 32 32" aria-hidden="true">
      <defs>
        <linearGradient id="brand-gradient" x1="0" y1="0" x2="1" y2="1">
          <stop offset="0" stopColor="#4f46e5" />
          <stop offset=".6" stopColor="#7c3aed" />
          <stop offset="1" stopColor="#0891b2" />
        </linearGradient>
      </defs>
      <rect width="32" height="32" rx="9" fill="url(#brand-gradient)" />
      <circle cx="14.5" cy="14.5" r="6" fill="none" stroke="#fff" strokeWidth="2.4" />
      <path d="m19 19 5 5" stroke="#fff" strokeWidth="2.6" strokeLinecap="round" />
      <circle cx="14.5" cy="14.5" r="1.9" fill="#fff" />
    </svg>
  );
}

/* ---------- Status ---------- */

const STATUS_LABELS = {
  queued: 'Queued',
  running: 'Running',
  completed: 'Completed',
  failed: 'Failed',
  verification_required: 'Verification needed',
};

export function StatusBadge({ status }) {
  if (!status) return <span className="badge badge-none">Not run</span>;
  return (
    <span className={`badge badge-${status}`}>
      {(status === 'running' || status === 'queued') && <span className="pulse" aria-hidden="true" />}
      {status === 'completed' && <CheckIcon className="icon icon-xs" />}
      {STATUS_LABELS[status] || status}
    </span>
  );
}

/* ---------- Scores ---------- */

/** Circular score: the arc fills to the score, coloured by its band. */
export function ScoreRing({ score, size = 64, stroke = 6, label, caption }) {
  const radius = (size - stroke) / 2;
  const circumference = 2 * Math.PI * radius;
  const value = Math.max(0, Math.min(100, score ?? 0));
  return (
    <div className={`score-ring score-${scoreTone(score)}`} style={{ '--ring-size': `${size}px` }}>
      <svg viewBox={`0 0 ${size} ${size}`} width={size} height={size} aria-hidden="true">
        <circle className="score-ring-track" cx={size / 2} cy={size / 2} r={radius} strokeWidth={stroke} />
        <circle
          className="score-ring-arc"
          cx={size / 2}
          cy={size / 2}
          r={radius}
          strokeWidth={stroke}
          strokeDasharray={circumference}
          strokeDashoffset={circumference * (1 - value / 100)}
        />
      </svg>
      <span className="score-ring-value">
        <strong>{score ?? '–'}</strong>
        {caption && <small>{caption}</small>}
      </span>
      {label && <span className="visually-hidden">{label}</span>}
    </div>
  );
}

export function RecommendationTag({ score, children }) {
  return <span className={`rec-tag score-${scoreTone(score)}`}>{children}</span>;
}

const PARTS = [
  ['role_match', 'Role fit', '50%'],
  ['experience_match', 'Experience', '35%'],
  ['location_match', 'Location', '15%'],
];

/** "3.2 of 4 yrs" under the experience bar when someone is below the minimum. */
function experienceNote(candidate) {
  const minimum = candidate.minimum_experience;
  if (minimum == null || minimum <= 0 || candidate.experience_match >= 100) return '';
  const years = candidate.total_experience_years;
  if (years == null) return 'Years not stated';
  return `${Math.round(years * 10) / 10} of ${minimum} yrs`;
}

/** Role / experience / location bars; the weights match the backend formula. */
export function ScoreBreakdown({ candidate, compact = false }) {
  return (
    <dl className={`breakdown${compact ? ' breakdown-compact' : ''}`}>
      {PARTS.map(([key, label, weight]) => {
        const value = candidate[key];
        const note = key === 'experience_match' ? experienceNote(candidate) : '';
        return (
          <div className="breakdown-row" key={key}>
            <dt>
              {label}
              {!compact && <small>weight {weight}</small>}
            </dt>
            <dd>
              <span className="bar" aria-hidden="true">
                <span className={`bar-fill score-${scoreTone(value)}`} style={{ '--fill': `${value ?? 0}%` }} />
              </span>
              <span className="bar-value">{value ?? '–'}</span>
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

const AVATAR_TONES = 6;

function nameHash(name) {
  let hash = 0;
  for (const char of name || '?') hash = (hash * 31 + char.charCodeAt(0)) >>> 0;
  return hash;
}

export function Avatar({ name, initials, size = 'md' }) {
  return (
    <span className={`avatar avatar-${size} avatar-tone-${nameHash(name) % AVATAR_TONES}`} aria-hidden="true">
      {initials}
    </span>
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

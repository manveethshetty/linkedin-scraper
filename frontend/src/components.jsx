import { scoreTone } from './format.js';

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
      {status === 'running' && <span className="pulse" aria-hidden="true" />}
      {STATUS_LABELS[status] || status}
    </span>
  );
}

export function ScoreTile({ score, label, size = 'md' }) {
  return (
    <div className={`score-tile score-${scoreTone(score)} score-tile-${size}`}>
      <strong>{score ?? '–'}</strong>
      {label && <span>{label}</span>}
    </div>
  );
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
              {!compact && <small> · weight {weight}</small>}
            </dt>
            <dd>
              <span className="bar" aria-hidden="true">
                <span
                  className={`bar-fill score-${scoreTone(value)}`}
                  style={{ width: `${value ?? 0}%` }}
                />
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

export function ExternalIcon() {
  return (
    <svg className="icon" viewBox="0 0 20 20" aria-hidden="true">
      <path d="M11 3h6v6M17 3l-8 8M8 5H4v11h11v-4" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

export function ArrowLeftIcon() {
  return (
    <svg className="icon" viewBox="0 0 20 20" aria-hidden="true">
      <path d="M16 10H4m5-5-5 5 5 5" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

export function RefreshIcon() {
  return (
    <svg className="icon" viewBox="0 0 20 20" aria-hidden="true">
      <path d="M16 4v4h-4M4 16v-4h4M15.5 8A6 6 0 0 0 5 6.5M4.5 12A6 6 0 0 0 15 13.5" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

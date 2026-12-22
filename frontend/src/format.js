const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

export const ACTIVE_STATUSES = ['queued', 'running'];

/** "2023-01" -> "Jan 2023"; anything else is returned unchanged. */
export function formatMonth(value) {
  const match = /^(\d{4})-(\d{2})$/.exec(value || '');
  if (!match) return value || '';
  return `${MONTHS[Number(match[2]) - 1]} ${match[1]}`;
}

/** "Jan 2023 – Present", "Jan 2020 – Mar 2022", or "" when no dates. */
export function formatRange(start, end) {
  if (!start && !end) return '';
  return `${formatMonth(start) || 'Unknown'} – ${end ? formatMonth(end) : 'Present'}`;
}

export function formatYears(years) {
  if (years == null) return 'Not stated';
  const rounded = Math.round(years * 10) / 10;
  return `${rounded} ${rounded === 1 ? 'year' : 'years'}`;
}

/** "just now", "5 min ago", "2 h ago", "3 days ago", or a date. */
export function relativeTime(iso) {
  if (!iso) return '';
  const then = new Date(iso);
  const seconds = Math.round((Date.now() - then.getTime()) / 1000);
  if (seconds < 60) return 'just now';
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return `${minutes} min ago`;
  const hours = Math.round(minutes / 60);
  if (hours < 24) return `${hours} h ago`;
  const days = Math.round(hours / 24);
  if (days < 7) return `${days} ${days === 1 ? 'day' : 'days'} ago`;
  return then.toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' });
}

/** Colour band for a 0-100 score; matches the backend's recommendation bands. */
export function scoreTone(score) {
  if (score == null) return 'none';
  if (score >= 80) return 'high';
  if (score >= 60) return 'good';
  if (score >= 40) return 'fair';
  return 'low';
}

export function initials(name) {
  const parts = (name || '?').trim().split(/\s+/);
  return ((parts[0]?.[0] || '?') + (parts.length > 1 ? parts.at(-1)[0] : '')).toUpperCase();
}

export function locationLabel(location) {
  return location === 'Both' ? 'Mangaluru or Udupi' : location;
}

const ACRONYMS = new Set(['qa', 'ai', 'ui', 'ux', 'hr', 'it', 'ml', 'sql', 'sde', 'devops', 'seo', 'bi', 'erp', 'sap', 'ios', 'api']);
const SPECIAL = { devops: 'DevOps', ios: 'iOS' };

/** "qa engineer" -> "QA Engineer" for role_query keys. */
export function roleLabel(roleQuery) {
  if (!roleQuery) return '';
  return roleQuery
    .split(' ')
    .map((word) => SPECIAL[word] || (ACRONYMS.has(word) ? word.toUpperCase() : word.charAt(0).toUpperCase() + word.slice(1)))
    .join(' ');
}

/**
 * Group consecutive roles at the same company, keeping their order and dates:
 * [{ company, roles: [{ role, start_date, end_date, description }, ...] }].
 */
export function groupByCompany(history) {
  const groups = [];
  for (const job of history || []) {
    const key = (job.company || '').trim().toLowerCase();
    const last = groups.at(-1);
    if (last && key && last.key === key) {
      last.roles.push(job);
    } else {
      groups.push({ key, company: job.company, roles: [job] });
    }
  }
  return groups;
}

// Python's round() rounds halves to even; match it so the browser and the
// backend never disagree by one point.
function roundHalfEven(value) {
  const floor = Math.floor(value);
  const diff = value - floor;
  if (Math.abs(diff - 0.5) < 1e-9) return floor % 2 === 0 ? floor : floor + 1;
  return Math.round(value);
}

function recommendationFor(score) {
  if (score >= 80) return 'Highly Recommended';
  if (score >= 60) return 'Recommended';
  if (score >= 40) return 'Consider';
  return 'Low Match';
}

/**
 * Partial experience credit, the backend's experience_credit: the share of the
 * minimum a person has, capped at 100 (3.2 of 4 years gives 80).
 */
export function experienceCredit(years, minimumYears) {
  if (years == null) return 0;
  if (minimumYears <= 0 || years >= minimumYears) return 100;
  return Math.max(0, Math.min(100, roundHalfEven((years / minimumYears) * 100)));
}

/**
 * Re-score a result for another minimum-experience value, with the backend's
 * formula (score_candidate): role x 0.50 + experience x 0.35 + location x 0.15.
 * Also keeps the minimum, so the experience bar can show "3.2 of 4 yrs".
 */
export function rescore(candidate, minimumYears) {
  const years = candidate.total_experience_years;
  const experienceMatch = experienceCredit(years, minimumYears);
  const finalScore = roundHalfEven(
    candidate.role_match * 0.5 + experienceMatch * 0.35 + candidate.location_match * 0.15,
  );
  return {
    ...candidate,
    experience_match: experienceMatch,
    minimum_experience: minimumYears,
    final_score: finalScore,
    recommendation: recommendationFor(finalScore),
  };
}

/** 102 seconds -> "1m 42s"; 8 -> "8s". */
export function formatDuration(totalSeconds) {
  if (totalSeconds == null || !Number.isFinite(totalSeconds)) return '';
  const seconds = Math.max(0, Math.round(totalSeconds));
  const minutes = Math.floor(seconds / 60);
  if (!minutes) return `${seconds}s`;
  const hours = Math.floor(minutes / 60);
  if (hours) return `${hours}h ${minutes % 60}m`;
  return `${minutes}m ${String(seconds % 60).padStart(2, '0')}s`;
}

/** Seconds between two ISO times (the second defaults to now). */
export function secondsBetween(startIso, endIso, now = Date.now()) {
  if (!startIso) return null;
  const end = endIso ? new Date(endIso).getTime() : now;
  return (end - new Date(startIso).getTime()) / 1000;
}

export function plural(count, one, many = `${one}s`) {
  return `${count} ${count === 1 ? one : many}`;
}

/** "QA Engineer · Mangaluru · 2+ yrs" for a search's criteria. */
export function searchLabel(criteria, minimumYears) {
  if (!criteria) return '';
  const years = minimumYears ?? criteria.minimum_experience;
  const parts = [criteria.technical_role, locationLabel(criteria.work_location)];
  if (years != null) parts.push(`${years}+ yrs`);
  return parts.join(' · ');
}

export const MAX_PROFILES_TO_FETCH = 500;
const PROFILE_PRICE_USD = 0.004;  // Apify profile scraper, per profile
const PAGE_PRICE_USD = 0.1;       // Apify profile search, per page of 25
const PAGE_SIZE = 25;

/**
 * Highest likely Apify cost of fetching `count` new profiles, mirroring the
 * backend's paging (api_source.pages_per_city): each city reads enough pages
 * for its share plus one.
 */
export function estimateFetchCost(count, workLocation) {
  if (!Number.isInteger(count) || count < 1) return null;
  const cities = workLocation === 'Both' ? 2 : 1;
  const share = Math.ceil(count / cities);
  const pages = cities * Math.min(100, Math.ceil(share / PAGE_SIZE) + 1);
  return count * PROFILE_PRICE_USD + pages * PAGE_PRICE_USD;
}

export function formatUsd(amount) {
  return `$${amount.toFixed(2)}`;
}

/** Whole number 1-500 from a form field, or null. */
export function parseProfileCount(value) {
  const text = String(value ?? '').trim();
  if (!/^\d+$/.test(text)) return null;
  const count = Number(text);
  return count >= 1 && count <= MAX_PROFILES_TO_FETCH ? count : null;
}

const LAST_COUNT_KEY = 'talentscout.profilesToFetch';

export function lastProfileCount() {
  try {
    return window.localStorage.getItem(LAST_COUNT_KEY) || '';
  } catch {
    return '';
  }
}

export function rememberProfileCount(count) {
  try {
    window.localStorage.setItem(LAST_COUNT_KEY, String(count));
  } catch {
    // Private mode: the field just starts empty next time.
  }
}

/** Plain-text label for a run's state in tables. */
export function runLabel(run) {
  if (!run) return 'Not run';
  if (run.status === 'running') return 'Running';
  if (run.status === 'queued') return 'Queued';
  if (run.status === 'failed') return 'Failed';
  if (run.status === 'verification_required') return 'Stopped';
  return relativeTime(run.finished_at || run.started_at) || 'Completed';
}

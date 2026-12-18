import {
  AlertIcon,
  CheckCircleIcon,
  CheckIcon,
  LayersIcon,
  RadarIcon,
  SparklesIcon,
  TargetIcon,
  useNow,
} from './components.jsx';
import { ACTIVE_STATUSES, formatDuration, plural, secondsBetween } from './format.js';

const STAGES = [
  { key: 'search', title: 'Discover', detail: 'Searching LinkedIn', icon: RadarIcon },
  { key: 'fetch', title: 'Fetch profiles', detail: 'Reading full profiles', icon: LayersIcon },
  { key: 'assess', title: 'AI assessment', detail: 'Gemini scoring', icon: SparklesIcon },
  { key: 'done', title: 'Results ready', detail: 'Ranked by fit', icon: TargetIcon },
];
const ORDER = STAGES.map((stage) => stage.key);

const HEADLINES = {
  queued: 'Waiting for the previous search to finish',
  search: 'Discovering candidates on LinkedIn',
  fetch: 'Fetching full profiles',
  assess: 'Gemini is assessing candidates',
};

function stageCount(stage, progress) {
  if (progress?.stage !== stage.key) return null;
  const { done, total } = progress;
  if (stage.key === 'search') return done ? plural(done, 'page') + ' read' : 'Starting…';
  if (Number.isInteger(total) && total > 0) return `${done ?? 0} of ${total}`;
  if (stage.key === 'assess' && total === 0) return 'Nothing new to score';
  return 'In progress…';
}

function ProgressRing({ percent, indeterminate }) {
  const size = 132;
  const stroke = 10;
  const radius = (size - stroke) / 2;
  const circumference = 2 * Math.PI * radius;
  return (
    <div
      className={`tracker-ring${indeterminate ? ' is-indeterminate' : ''}`}
      role="progressbar"
      aria-label="Search progress"
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={indeterminate ? undefined : percent}
    >
      <svg viewBox={`0 0 ${size} ${size}`} width={size} height={size} aria-hidden="true">
        <defs>
          <linearGradient id="tracker-gradient" x1="0" y1="0" x2="1" y2="1">
            <stop offset="0" stopColor="#4f46e5" />
            <stop offset=".55" stopColor="#7c3aed" />
            <stop offset="1" stopColor="#06b6d4" />
          </linearGradient>
        </defs>
        <circle className="tracker-ring-track" cx={size / 2} cy={size / 2} r={radius} strokeWidth={stroke} />
        <circle
          className="tracker-ring-arc"
          cx={size / 2}
          cy={size / 2}
          r={radius}
          strokeWidth={stroke}
          strokeDasharray={circumference}
          strokeDashoffset={circumference * (1 - (percent ?? 0) / 100)}
        />
      </svg>
      <span className="tracker-ring-label">
        <strong>{percent ?? 0}<small>%</small></strong>
        <span>complete</span>
      </span>
    </div>
  );
}

function LiveStats({ stats, progress, elapsed }) {
  const items = [];
  if (stats.source) items.push(['Source', stats.source]);
  if (stats.people_seen != null) items.push(['People found', stats.people_seen]);
  if (stats.already_stored) items.push(['Already on file', stats.already_stored]);
  if (stats.new_people != null) items.push(['New to fetch', stats.new_people]);
  if (progress.stage === 'assess' && Number.isInteger(progress.total)) {
    items.push(['Assessed', `${progress.done ?? 0} / ${progress.total}`]);
  }
  items.push(['Elapsed', formatDuration(elapsed) || '0s']);
  return (
    <dl className="tracker-stats">
      {items.map(([label, value]) => (
        <div key={label}>
          <dt>{label}</dt>
          <dd>{value}</dd>
        </div>
      ))}
    </dl>
  );
}

/** Live view of a queued or running search; a summary once it completes. */
export default function RunTracker({ run }) {
  const active = run && ACTIVE_STATUSES.includes(run.status);
  const now = useNow(active);
  if (!run) return null;

  if (run.status === 'completed') return <RunSummary run={run} />;
  if (!active) return null;

  const progress = run.progress || { stage: run.status === 'queued' ? 'queued' : 'search', stats: {} };
  const stats = progress.stats || {};
  const stage = run.status === 'queued' ? 'queued' : progress.stage || 'search';
  const currentIndex = Math.max(0, ORDER.indexOf(stage));
  const elapsed = secondsBetween(run.started_at, null, now);
  const indeterminate = stage === 'fetch' && !Number.isInteger(progress.total);
  const percent = run.status === 'queued' ? 0 : progress.percent ?? 2;

  return (
    <section className="tracker" aria-labelledby="tracker-title">
      <div className="tracker-aurora" aria-hidden="true" />
      <div className="tracker-main">
        <ProgressRing percent={percent} indeterminate={indeterminate} />
        <div className="tracker-copy">
          <p className="eyebrow eyebrow-on-dark">
            <span className="live-dot" aria-hidden="true" /> Live · updates by itself
          </p>
          <h2 id="tracker-title">{HEADLINES[stage] || 'Search in progress'}</h2>
          <p className="tracker-activity" role="status" aria-live="polite" aria-atomic="true">
            {stage === 'assess' && stats.current_name ? (
              <>
                Reading <strong>{stats.current_name}</strong>&apos;s profile
                <span className="typing" aria-hidden="true"><i /><i /><i /></span>
              </>
            ) : (
              run.message || 'Getting started…'
            )}
          </p>
          <LiveStats stats={stats} progress={progress} elapsed={elapsed} />
        </div>
      </div>

      <ol className="stepper-track" aria-label="Search stages">
        {STAGES.map((item, index) => {
          const state = run.status === 'queued' ? 'pending'
            : index < currentIndex ? 'done' : index === currentIndex ? 'active' : 'pending';
          const StepIcon = item.icon;
          const count = state === 'active' ? stageCount(item, progress) : null;
          const fraction = state === 'active' && Number.isInteger(progress.total) && progress.total > 0
            ? (progress.done ?? 0) / progress.total : null;
          return (
            <li key={item.key} className={`step step-${state}`} aria-current={state === 'active' ? 'step' : undefined}>
              <span className="step-icon" aria-hidden="true">
                {state === 'done' ? <CheckIcon /> : <StepIcon />}
              </span>
              <span className="step-text">
                <strong>{item.title}</strong>
                <span>{count || (state === 'done' ? 'Done' : item.detail)}</span>
              </span>
              {state === 'active' && (
                <span className={`step-bar${fraction == null ? ' is-indeterminate' : ''}`} aria-hidden="true">
                  <span style={{ '--fill': `${Math.round((fraction ?? 0.35) * 100)}%` }} />
                </span>
              )}
              <span className="visually-hidden">
                {state === 'done' ? ' (finished)' : state === 'active' ? ' (in progress)' : ' (not started)'}
              </span>
            </li>
          );
        })}
      </ol>
    </section>
  );
}

function RunSummary({ run }) {
  const stats = run.progress?.stats || {};
  const duration = secondsBetween(run.started_at, run.finished_at);
  // Only shown right after a run in this backend session, while its numbers are known.
  if (!Object.keys(stats).length || duration == null) return null;
  const finishedRecently = Date.now() - new Date(run.finished_at).getTime() < 30 * 60 * 1000;
  if (!finishedRecently) return null;
  const parts = [];
  if (stats.profiles_fetched != null) parts.push(plural(stats.profiles_fetched, 'new profile'));
  if (stats.already_stored) parts.push(`${stats.already_stored} already on file`);
  if (stats.assessed != null) parts.push(`${stats.assessed} assessed by Gemini`);
  if (stats.screened_out) parts.push(`${stats.screened_out} unrelated on file skipped`);
  if (stats.daily_limit_reached) parts.push('daily profile limit reached');
  return (
    <div className="run-summary" role="status">
      <CheckCircleIcon className="icon run-summary-icon" />
      <p>
        <strong>Search complete in {formatDuration(duration)}</strong>
        {parts.length > 0 && <span> · {parts.join(' · ')}</span>}
        {stats.source && <span className="run-summary-source"> · via {stats.source}</span>}
      </p>
    </div>
  );
}

export function RunProblem({ run }) {
  if (!run) return null;
  if (run.waiting_for === 'captcha') {
    return (
      <div className="notice notice-warning" role="alert">
        <AlertIcon className="icon notice-icon" />
        <div>
          <h2>LinkedIn wants a CAPTCHA solved</h2>
          <p>
            The legacy scraper&apos;s browser window on the TalentScout computer is showing LinkedIn&apos;s
            check. Solve it there and the search carries on. If nobody does within{' '}
            {run.captcha_wait_minutes ?? 5} minutes, the run stops.
          </p>
        </div>
      </div>
    );
  }
  if (run.status === 'verification_required') {
    return (
      <div className="notice notice-warning" role="alert">
        <AlertIcon className="icon notice-icon" />
        <div>
          <h2>LinkedIn needs manual verification</h2>
          <p>{run.message}</p>
          <p>Scheduled daily searches are paused until a search is started from here again.</p>
        </div>
      </div>
    );
  }
  if (run.status === 'failed') {
    return (
      <div className="notice notice-error" role="alert">
        <AlertIcon className="icon notice-icon" />
        <div>
          <h2>The last run did not finish</h2>
          <p className="notice-detail">{run.message || 'Unknown error.'}</p>
          <p>Everyone saved before it stopped is kept. Run the search again to continue.</p>
        </div>
      </div>
    );
  }
  return null;
}


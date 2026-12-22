import { useEffect, useRef, useState } from 'react';
import { AlertIcon, CheckIcon, useNow } from './components.jsx';
import {
  ACTIVE_STATUSES, formatDuration, initials, locationLabel, plural, secondsBetween,
} from './format.js';

const STAGES = [
  { key: 'search', title: 'Find people' },
  { key: 'fetch', title: 'Fetch profiles' },
  { key: 'assess', title: 'Assess fit' },
  { key: 'done', title: 'Results ready' },
];
const ORDER = STAGES.map((stage) => stage.key);

const HEADLINES = {
  queued: 'Waiting for the previous search to finish',
  search: 'Finding people on LinkedIn',
  fetch: 'Fetching full profiles',
  assess: 'Assessing candidates for the role',
};

const RING_RADIUS = 62;
const RING_LENGTH = 2 * Math.PI * RING_RADIUS;
const FEED_SIZE = 4;

function ago(at, now) {
  const seconds = Math.max(0, Math.round((now - at) / 1000));
  if (seconds < 10) return 'just now';
  if (seconds < 60) return `${seconds}s ago`;
  return `${Math.round(seconds / 60)}m ago`;
}

/** The count under a step, from the run's stats so it survives a reload. */
function stepCount(key, state, progress, stats) {
  if (key === 'search') {
    if (stats.people_seen != null) return `${stats.people_seen} found`;
    return state === 'active' && progress.done ? plural(progress.done, 'page') + ' read' : '';
  }
  if (key === 'fetch') {
    if (stats.profiles_fetched != null) return `${stats.profiles_fetched} fetched`;
    if (stats.new_people != null) return `${stats.new_people} to fetch`;
    return '';
  }
  if (key === 'assess') {
    if (state === 'active' && Number.isInteger(progress.total)) {
      return progress.total ? `${progress.done ?? 0} of ${progress.total}` : 'Nothing new';
    }
    return stats.assessed != null && state === 'done' ? `${stats.assessed} assessed` : '';
  }
  return '';
}

/**
 * What the page remembers between polls: recent log lines, the last few
 * people read, and how fast assessments are finishing (for time left).
 */
function useRunMemory(run, stage) {
  const [feed, setFeed] = useState([]);
  const [names, setNames] = useState([]);
  const pace = useRef(null);
  const message = run?.message;
  const currentName = run?.progress?.stats?.current_name;
  const done = run?.progress?.done;

  useEffect(() => {
    if (!message) return;
    setFeed((items) => (items[0]?.text === message
      ? items
      : [{ text: message, stage, at: Date.now() }, ...items].slice(0, FEED_SIZE)));
  }, [message, stage]);

  useEffect(() => {
    if (!currentName) return;
    setNames((items) => (items[0] === currentName
      ? items
      : [currentName, ...items.filter((name) => name !== currentName)].slice(0, 3)));
  }, [currentName]);

  useEffect(() => {
    if (stage !== 'assess' || !Number.isInteger(done)) {
      pace.current = null;
    } else if (!pace.current) {
      pace.current = { at: Date.now(), done };
    }
  }, [stage, done]);

  return { feed, names, pace: pace.current };
}

function timeLeft(stage, progress, pace, now) {
  if (stage !== 'assess' || !pace || !Number.isInteger(progress.total)) return '';
  const finished = (progress.done ?? 0) - pace.done;
  if (finished < 3) return '';
  const perSecond = finished / Math.max(1, (now - pace.at) / 1000);
  const seconds = (progress.total - (progress.done ?? 0)) / perSecond;
  if (seconds < 60) return 'under a minute left';
  return `about ${Math.ceil(seconds / 60)} min left`;
}

function Tiles({ items }) {
  return (
    <dl className="run-tiles">
      {items.map(({ label, value, of, tone }) => (
        <div key={label} className={`run-tile tone-${tone}`}>
          <dt>{label}</dt>
          <dd>
            {value}
            {of != null && <span className="run-tile-of"> / {of}</span>}
          </dd>
        </div>
      ))}
    </dl>
  );
}

function Meter({ percent, caption, names }) {
  const bubbles = [0, 1, 2].map((index) => names[index]);
  return (
    <div
      className="run-meter"
      role="progressbar"
      aria-label="Search progress"
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={percent}
      aria-valuetext={caption ? `${percent}%, ${caption}` : `${percent}%`}
    >
      <span className="run-radar" aria-hidden="true" />
      <span className="run-radar run-radar-late" aria-hidden="true" />
      {bubbles.map((name, index) => (
        <span key={index} className={`run-bubble run-bubble-${index + 1}`} aria-hidden="true">
          {name ? initials(name) : ''}
        </span>
      ))}
      <svg viewBox="0 0 150 150" aria-hidden="true">
        <circle className="run-ring-track" cx="75" cy="75" r={RING_RADIUS} />
        <circle
          className="run-ring-fill"
          cx="75"
          cy="75"
          r={RING_RADIUS}
          strokeDasharray={RING_LENGTH}
          strokeDashoffset={RING_LENGTH * (1 - Math.min(100, Math.max(0, percent)) / 100)}
          transform="rotate(-90 75 75)"
        />
      </svg>
      <div className="run-meter-text" aria-hidden="true">
        <b>{percent}%</b>
        {caption && <span>{caption}</span>}
      </div>
    </div>
  );
}

function criteriaLine(criteria, run) {
  return [
    criteria?.technical_role,
    criteria?.work_location && locationLabel(criteria.work_location),
    run.profiles_to_fetch && plural(run.profiles_to_fetch, 'profile'),
  ].filter(Boolean).join(' · ');
}

/** Live view of a queued or running search; a summary once it completes. */
export default function RunTracker({ run, criteria }) {
  const active = run && ACTIVE_STATUSES.includes(run.status);
  const now = useNow(active);
  const progress = run?.progress || { stage: run?.status === 'queued' ? 'queued' : 'search', stats: {} };
  const stats = progress.stats || {};
  const stage = run?.status === 'queued' ? 'queued' : progress.stage || 'search';
  const memory = useRunMemory(run, stage);

  if (!run) return null;
  if (run.status === 'completed') return <RunSummary run={run} criteria={criteria} />;
  if (!active) return null;

  const currentIndex = Math.max(0, ORDER.indexOf(stage));
  const elapsed = secondsBetween(run.started_at, null, now);
  const percent = run.status === 'queued' ? 0 : progress.percent ?? 2;
  const left = timeLeft(stage, progress, memory.pace, now);
  const activity = stage === 'assess' && stats.current_name
    ? `Reading ${stats.current_name}'s profile`
    : run.message || 'Getting started';

  const tiles = [];
  if (run.profiles_to_fetch) tiles.push({ label: 'Requested', value: run.profiles_to_fetch, tone: 'purple' });
  if (stats.people_seen != null) tiles.push({ label: 'People found', value: stats.people_seen, tone: 'blue' });
  if (stats.already_stored) tiles.push({ label: 'Already on file', value: stats.already_stored, tone: 'gray' });
  if (stage === 'assess' && Number.isInteger(progress.total)) {
    tiles.push({ label: 'Assessed', value: progress.done ?? 0, of: progress.total, tone: 'teal' });
  } else if (stats.new_people != null) {
    tiles.push({ label: 'New to fetch', value: stats.new_people, tone: 'teal' });
  }
  tiles.push({ label: 'Elapsed', value: formatDuration(elapsed) || '0s', tone: 'amber' });

  return (
    <section className="run-card" aria-labelledby="tracker-title">
      <div className="run-hero">
        <div className="run-hero-top">
          <div className="run-hero-text">
            <p className="run-kicker">{criteriaLine(criteria, run)}</p>
            <h2 className="run-headline" id="tracker-title">{HEADLINES[stage] || 'Search in progress'}</h2>
            <p className="run-activity" role="status" aria-live="polite" aria-atomic="true">
              <span className="run-live" aria-hidden="true" />
              {activity}
            </p>
            <p className="run-note">You can leave this page. The search keeps running.</p>
          </div>
          <Meter percent={percent} caption={left} names={memory.names} />
        </div>
        <ol className="run-steps" aria-label="Search stages">
          <li className="run-steps-line" aria-hidden="true">
            <span style={{ width: `${(Math.min(currentIndex, 3) / 3) * 100}%` }} />
          </li>
          {STAGES.map((item, index) => {
            const state = run.status === 'queued' ? 'pending'
              : index < currentIndex ? 'done' : index === currentIndex ? 'active' : 'pending';
            const count = stepCount(item.key, state, progress, stats);
            return (
              <li key={item.key} className={`run-step is-${state}`} aria-current={state === 'active' ? 'step' : undefined}>
                <span className="run-step-mark" aria-hidden="true">
                  {state === 'done' ? <CheckIcon className="icon icon-xs" /> : index + 1}
                </span>
                <span className="run-step-title">{item.title}</span>
                <span className="run-step-count">{count || '\u00a0'}</span>
                <span className="visually-hidden">
                  {state === 'done' ? ' (finished)' : state === 'active' ? ' (in progress)' : ' (not started)'}
                </span>
              </li>
            );
          })}
        </ol>
      </div>
      <div className="run-body">
        <Tiles items={tiles} />
        {memory.feed.length > 0 && (
          <ul className="run-feed" aria-label="Recent activity">
            {memory.feed.map((item) => (
              <li key={`${item.at}-${item.text}`}>
                <span className="run-feed-time">{ago(item.at, now)}</span>
                <span className={`run-feed-dot${item.stage === stage ? ' is-current' : ''}`} aria-hidden="true" />
                <span>{item.text}</span>
              </li>
            ))}
          </ul>
        )}
      </div>
    </section>
  );
}

function RunSummary({ run, criteria }) {
  const stats = run.progress?.stats || {};
  const duration = secondsBetween(run.started_at, run.finished_at);
  // Only shown right after a run in this backend session, while its numbers are known.
  if (!Object.keys(stats).length || duration == null) return null;
  const finishedRecently = Date.now() - new Date(run.finished_at).getTime() < 30 * 60 * 1000;
  if (!finishedRecently) return null;
  const tiles = [];
  if (stats.profiles_fetched != null) {
    tiles.push({ label: 'New profiles', value: stats.profiles_fetched, of: run.profiles_to_fetch, tone: 'blue' });
  }
  if (stats.assessed != null) tiles.push({ label: 'Assessed', value: stats.assessed, tone: 'teal' });
  if (stats.already_stored) tiles.push({ label: 'Already on file', value: stats.already_stored, tone: 'gray' });
  if (stats.screened_out) tiles.push({ label: 'Unrelated skipped', value: stats.screened_out, tone: 'amber' });
  return (
    <section className="run-card" role="status" aria-label="Search complete">
      <div className="run-hero run-hero-done">
        <span className="run-done-mark" aria-hidden="true"><CheckIcon className="icon" /></span>
        <div>
          <p className="run-kicker">{criteriaLine(criteria, run)}</p>
          <p className="run-headline">Search complete in {formatDuration(duration)}</p>
          <p className="run-note">The ranked list is below.</p>
        </div>
      </div>
      {tiles.length > 0 && <div className="run-body"><Tiles items={tiles} /></div>}
    </section>
  );
}

export function RunProblem({ run }) {
  if (!run || run.status !== 'failed') return null;
  return (
    <div className="notice notice-error" role="alert">
      <AlertIcon className="icon" />
      <div>
        <p className="notice-title">The last run did not finish</p>
        <p className="notice-detail">{run.message || 'Unknown error.'}</p>
        <p>Everyone saved before it stopped is kept. Run the search again to continue.</p>
      </div>
    </div>
  );
}

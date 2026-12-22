import { useEffect, useState } from 'react';
import { Link, useParams, useSearchParams } from 'react-router-dom';
import { apiRequest, applyTag, rejectCandidates, restoreCandidates, untag } from '../api.js';
import {
  AlertIcon,
  ArrowLeftIcon,
  Avatar,
  ErrorState,
  ExternalIcon,
  RejectButton,
  ScoreBar,
  ScoreBreakdown,
  SkillChips,
  TagPicker,
  UndoIcon,
  XIcon,
} from '../components.jsx';
import {
  formatRange,
  formatYears,
  groupByCompany,
  initials,
  relativeTime,
  rescore,
  roleLabel,
  searchLabel,
} from '../format.js';

function EmploymentHistory({ history }) {
  const groups = groupByCompany(history);
  return (
    <section className="panel panel-pad" aria-labelledby="history-title">
      <h2 id="history-title" className="section-title heading-blue">Experience</h2>
      {!groups.length ? <p className="muted">No employment history listed.</p> : (
        <ol className="companies">
          {groups.map((group, groupIndex) => (
            <li className="company" key={`${group.key}-${groupIndex}`}>
              <span className="company-logo" aria-hidden="true">
                {(group.company || '?').trim().charAt(0).toUpperCase()}
              </span>
              <div>
                <h3 className="company-name">{group.company || 'Company not stated'}</h3>
                <ol className="roles">
                  {group.roles.map((job, index) => (
                    <li className="role" key={`${job.role}-${job.start_date}-${index}`}>
                      <h4>{job.role || 'Role not stated'}</h4>
                      {(job.start_date || job.end_date || job.duration || job.location) && (
                        <p className="role-dates">
                          {formatRange(job.start_date, job.end_date)}
                          {job.duration && <span> · {job.duration}</span>}
                          {job.location && <span> · {job.location}</span>}
                        </p>
                      )}
                      {job.description && <p className="role-description">{job.description}</p>}
                    </li>
                  ))}
                </ol>
              </div>
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}

function Assessment({ candidate }) {
  const summary = candidate.ai_summary || candidate.summary;
  const role = roleLabel(candidate.role_query);
  if (!summary && !candidate.strengths?.length && !candidate.concerns?.length && !candidate.selection_reason) {
    return (
      <section className="panel panel-pad" aria-labelledby="assessment-title">
        <h2 id="assessment-title" className="section-title heading-purple">Assessment</h2>
        <p className="muted">This person has not been assessed for any role yet.</p>
      </section>
    );
  }
  return (
    <section className="panel panel-pad" aria-labelledby="assessment-title">
      <h2 id="assessment-title" className="section-title heading-purple">Assessment for {role}</h2>
      {summary && <p className="prose">{summary}</p>}
      {candidate.selection_reason && (
        <div className="callout">
          <h3>Why shortlist</h3>
          <p>{candidate.selection_reason}</p>
        </div>
      )}
      {(candidate.strengths?.length > 0 || candidate.concerns?.length > 0) && (
        <div className="pros-cons">
          {candidate.strengths?.length > 0 && (
            <div className="pros">
              <h3>Strengths</h3>
              <ul className="points">
                {candidate.strengths.map((item) => <li key={item}>{item}</li>)}
              </ul>
            </div>
          )}
          {candidate.concerns?.length > 0 && (
            <div className="cons">
              <h3>Concerns</h3>
              <ul className="points">
                {candidate.concerns.map((item) => <li key={item}>{item}</li>)}
              </ul>
            </div>
          )}
        </div>
      )}
      {candidate.assessed_at && (
        <p className="assessment-meta">Assessed for {role} {relativeTime(candidate.assessed_at)}, from the profile data only.</p>
      )}
    </section>
  );
}

/** Tags and reject/restore: what the talent acquisition team records. */
function RecruiterActions({ candidate, allTags, onChanged }) {
  const [error, setError] = useState('');
  const ids = [candidate.candidate_id];
  async function run(action) {
    setError('');
    try {
      await action();
      await onChanged();
    } catch (requestError) {
      setError(requestError.message);
    }
  }
  return (
    <section className="panel panel-pad" aria-labelledby="recruiter-title">
      <h2 id="recruiter-title" className="section-title heading-amber">Tags and status</h2>
      {candidate.tags?.length ? (
        <ul className="tag-list">
          {candidate.tags.map((tag) => (
            <li key={tag.id} className="tag-chip">
              {tag.name}
              <button
                className="icon-button icon-button-sm" type="button" aria-label={`Remove tag ${tag.name}`}
                onClick={() => run(() => untag(tag.id, ids))}
              >
                <XIcon className="icon icon-xs" />
              </button>
            </li>
          ))}
        </ul>
      ) : (
        <p className="muted">No tags yet.</p>
      )}
      <div className="recruiter-buttons">
        <TagPicker
          tags={allTags.filter((tag) => !candidate.tags?.some((own) => own.id === tag.id))}
          onApply={async (tag) => {
            await applyTag(tag, ids);
            await onChanged();
          }}
        />
        {candidate.rejected ? (
          <button className="button button-secondary button-sm" type="button" onClick={() => run(() => restoreCandidates(ids))}>
            <UndoIcon className="icon icon-sm" /> Restore
          </button>
        ) : (
          <RejectButton onReject={async (reason) => {
            await rejectCandidates(ids, reason);
            await onChanged();
          }} />
        )}
      </div>
      {error && <p className="field-error" role="alert">{error}</p>}
    </section>
  );
}

/** Segmented choice between the roles this person was assessed for. */
function RoleSwitcher({ roles, current, onChange }) {
  if (roles.length < 2) return null;
  return (
    <div className="role-switcher">
      <span className="role-switcher-label" id="role-switcher-label">Assessed for</span>
      <div className="segmented" role="group" aria-labelledby="role-switcher-label">
        {roles.map((role) => (
          <button
            key={role.role_query}
            type="button"
            className="segment-button"
            aria-pressed={role.role_query === current}
            onClick={() => onChange(role.role_query)}
          >
            {roleLabel(role.role_query)}
            <span className="segment-count">{role.ai_score}</span>
          </button>
        ))}
      </div>
    </div>
  );
}

export default function CandidateDetails() {
  const { candidateId } = useParams();
  const [params, setParams] = useSearchParams();
  const fromSearch = params.get('search');
  const roleParam = params.get('role');
  // The results page passes its "Min. years" filter along.
  const yearsParam = params.get('years');
  const [loaded, setLoaded] = useState(null);
  const [allTags, setAllTags] = useState([]);
  const [error, setError] = useState('');
  const [reloadKey, setReloadKey] = useState(0);

  useEffect(() => {
    let active = true;
    setError('');
    // A role picked on this page wins; otherwise the search we came from;
    // otherwise the backend shows the best role fit.
    const query = roleParam
      ? `?role=${encodeURIComponent(roleParam)}`
      : fromSearch ? `?search_id=${encodeURIComponent(fromSearch)}` : '';
    Promise.all([
      apiRequest(`/api/candidates/${encodeURIComponent(candidateId)}${query}`),
      apiRequest('/api/tags'),
    ])
      .then(([payload, tagPayload]) => {
        if (!active) return;
        setLoaded(payload.candidate);
        setAllTags(tagPayload.tags);
      })
      .catch((requestError) => active && setError(requestError.message));
    return () => {
      active = false;
    };
  }, [candidateId, fromSearch, roleParam, reloadKey]);

  function switchRole(roleQuery) {
    const next = new URLSearchParams(params);
    next.set('role', roleQuery);
    setParams(next, { replace: true });
  }

  const back = fromSearch
    ? <Link className="back-link" to={`/search/${fromSearch}`}><ArrowLeftIcon className="icon icon-sm" /> Back to results</Link>
    : <Link className="back-link" to="/candidate-bank"><ArrowLeftIcon className="icon icon-sm" /> Candidates</Link>;

  if (error) {
    return (
      <section>
        {back}
        <ErrorState message={error} onRetry={() => setReloadKey((key) => key + 1)} />
      </section>
    );
  }
  if (!loaded) {
    return (
      <section aria-busy="true">
        <p className="visually-hidden" role="status">Loading candidate…</p>
        {back}
        <span className="skeleton skeleton-block" />
        <div className="detail-grid">
          <span className="skeleton skeleton-block" />
          <span className="skeleton skeleton-block" />
        </div>
      </section>
    );
  }

  const scored = loaded.final_score != null;
  const criteria = loaded.search_criteria;
  // The results page's years filter applies only to that search's own score.
  const years = yearsParam !== null && Number(yearsParam) >= 0 && loaded.search_id === fromSearch
    ? Number(yearsParam)
    : criteria?.minimum_experience;
  const candidate = scored && years != null ? rescore(loaded, years) : loaded;
  const scoredRoles = loaded.scored_roles || [];
  const roleFit = candidate.ai_score ?? candidate.role_match;

  const history = candidate.employment_history?.length
    ? candidate.employment_history
    : candidate.timeline_json || [];
  const profileUrl = candidate.linkedin_url || candidate.source_url;
  return (
    <article aria-labelledby="candidate-name">
      {back}

      {candidate.rejected && (
        <div className="notice notice-warning" role="status">
          <AlertIcon className="icon" />
          <div>
            <p className="notice-title">Rejected {relativeTime(candidate.rejected_at)}</p>
            <p>
              {candidate.rejection_reason ? `Reason: ${candidate.rejection_reason}. ` : ''}
              Hidden from search results and the Candidates list until restored.
            </p>
          </div>
        </div>
      )}

      <header className="panel profile-header">
        <div>
          <div className="profile-identity">
            <Avatar initials={initials(candidate.name)} size="lg" />
            <div>
              <h1 className="profile-name" id="candidate-name">{candidate.name}</h1>
              {candidate.headline && <p className="profile-headline">{candidate.headline}</p>}
              <p className="profile-facts">
                <span>{candidate.work_location || 'Location not stated'}</span>
                <span>{formatYears(candidate.total_experience_years)}</span>
                {candidate.current_company && <span>{candidate.current_company}</span>}
                {candidate.created_at && (
                  <span title={new Date(candidate.created_at).toLocaleDateString()}>
                    found {relativeTime(candidate.created_at)}
                  </span>
                )}
              </p>
              {profileUrl && (
                <div className="profile-actions">
                  <a className="button button-linkedin button-sm" href={profileUrl} target="_blank" rel="noreferrer">
                    LinkedIn <ExternalIcon className="icon icon-xs" />
                    <span className="visually-hidden"> (opens in a new tab)</span>
                  </a>
                </div>
              )}
            </div>
          </div>
          <RoleSwitcher roles={scoredRoles} current={candidate.role_query} onChange={switchRole} />
        </div>

        {roleFit != null && (
          <div className="profile-scores">
            <div className="metric">
              <p className="metric-label">Role fit</p>
              <ScoreBar score={roleFit} size="lg" label={`Role fit ${roleFit} of 100`} />
              <p className="metric-note">{roleLabel(candidate.role_query)} only</p>
            </div>
            <div className="metric">
              <p className="metric-label">Overall match</p>
              {scored ? (
                <>
                  <ScoreBar score={candidate.final_score} size="lg" label={`Overall match ${candidate.final_score} of 100`} />
                  <p className="metric-note">{candidate.recommendation}</p>
                </>
              ) : (
                <p className="metric-note">No saved search for this role.</p>
              )}
            </div>
            <p className="score-context">
              {scored
                ? <>Overall match is for <strong>{searchLabel(criteria, years)}</strong>: role fit 50%, experience 35%, location 15%.</>
                : 'Role fit is how well the person fits the role alone.'}
            </p>
          </div>
        )}
      </header>

      <div className="detail-grid">
        <div className="detail-main">
          <Assessment candidate={candidate} />
          {candidate.about && (
            <section className="panel panel-pad" aria-labelledby="about-title">
              <h2 id="about-title" className="section-title heading-gray">About</h2>
              <p className="prose preserve-lines">{candidate.about}</p>
            </section>
          )}
          <EmploymentHistory history={history} />
        </div>

        <aside className="detail-side">
          <RecruiterActions
            candidate={candidate}
            allTags={allTags}
            onChanged={async () => setReloadKey((key) => key + 1)}
          />
          {scored && (
            <section className="panel panel-pad" aria-labelledby="score-title">
              <h2 id="score-title" className="section-title heading-green">Overall match breakdown</h2>
              <ScoreBreakdown candidate={candidate} />
              <p className="metric-note">
                Role fit for {roleLabel(candidate.role_query)} is the same in every search. Experience earns
                partial credit up to the minimum, and location counts when the person is in the searched city.
              </p>
              {candidate.search_id && candidate.search_id !== fromSearch && (
                <p className="metric-note"><Link to={`/search/${candidate.search_id}`}>Open the {roleLabel(candidate.role_query)} search</Link></p>
              )}
            </section>
          )}

          <section className="panel panel-pad" aria-labelledby="skills-title">
            <h2 id="skills-title" className="section-title heading-purple">
              Skills {candidate.skills?.length > 0 && <span className="count">{candidate.skills.length}</span>}
            </h2>
            {candidate.skills?.length > 0
              ? <SkillChips skills={candidate.skills} />
              : <p className="muted">No skills listed.</p>}
          </section>

          <p className="source-note">
            Source: {candidate.consent_source || 'not recorded'} · last seen {relativeTime(candidate.last_seen_at)}
          </p>
        </aside>
      </div>
    </article>
  );
}

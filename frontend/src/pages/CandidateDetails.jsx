import { useEffect, useState } from 'react';
import { Link, useParams, useSearchParams } from 'react-router-dom';
import { apiRequest } from '../api.js';
import {
  ArrowLeftIcon,
  ExternalIcon,
  ScoreBreakdown,
  ScoreTile,
  SkillChips,
} from '../components.jsx';
import {
  formatRange,
  formatYears,
  groupByCompany,
  initials,
  locationLabel,
  relativeTime,
  rescore,
  roleLabel,
  scoreTone,
} from '../format.js';

function EmploymentHistory({ history }) {
  const groups = groupByCompany(history);
  return (
    <section className="panel section" aria-labelledby="history-title">
      <h2 id="history-title">Employment history</h2>
      {!groups.length ? <p className="muted-note">No employment history listed.</p> : (
      <ol className="companies">
        {groups.map((group, groupIndex) => (
          <li className="company" key={`${group.key}-${groupIndex}`}>
            <h3 className="company-name">{group.company || 'Company not stated'}</h3>
            <ol className="roles">
              {group.roles.map((job, index) => (
                <li className="role" key={`${job.role}-${job.start_date}-${index}`}>
                  <span className="role-dot" aria-hidden="true" />
                  <div>
                    <h4>{job.role || 'Role not stated'}</h4>
                    {(job.start_date || job.end_date || job.duration) && (
                      <p className="role-dates">
                        {formatRange(job.start_date, job.end_date)}
                        {job.duration && <span> · {job.duration}</span>}
                      </p>
                    )}
                    {job.description && <p className="role-description">{job.description}</p>}
                  </div>
                </li>
              ))}
            </ol>
          </li>
        ))}
      </ol>
      )}
    </section>
  );
}

function Assessment({ candidate }) {
  const hasSummary = Boolean(candidate.ai_summary || candidate.summary);
  if (!hasSummary && !candidate.strengths?.length && !candidate.concerns?.length && !candidate.selection_reason) {
    return null;
  }
  return (
    <section className="panel section" aria-labelledby="assessment-title">
      <h2 id="assessment-title">
        AI assessment
        {candidate.role_query && <span className="section-note"> for {roleLabel(candidate.role_query)}</span>}
      </h2>
      {hasSummary && <p className="prose">{candidate.ai_summary || candidate.summary}</p>}
      {candidate.selection_reason && (
        <div className="callout">
          <h3>Why select</h3>
          <p>{candidate.selection_reason}</p>
        </div>
      )}
      <div className="pros-cons">
        {candidate.strengths?.length > 0 && (
          <div>
            <h3>Strengths</h3>
            <ul className="points points-good">
              {candidate.strengths.map((item) => <li key={item}>{item}</li>)}
            </ul>
          </div>
        )}
        {candidate.concerns?.length > 0 && (
          <div>
            <h3>Concerns</h3>
            <ul className="points points-warn">
              {candidate.concerns.map((item) => <li key={item}>{item}</li>)}
            </ul>
          </div>
        )}
      </div>
      {candidate.assessed_at && (
        <p className="muted-note">Assessed {relativeTime(candidate.assessed_at)} by Gemini from the profile data only.</p>
      )}
    </section>
  );
}

export default function CandidateDetails() {
  const { candidateId } = useParams();
  const [params] = useSearchParams();
  const fromSearch = params.get('search');
  // The results page passes its "Minimum years" filter along.
  const yearsParam = params.get('years');
  const [loaded, setLoaded] = useState(null);
  const [error, setError] = useState('');

  useEffect(() => {
    let active = true;
    const query = fromSearch ? `?search_id=${encodeURIComponent(fromSearch)}` : '';
    apiRequest(`/api/candidates/${encodeURIComponent(candidateId)}${query}`)
      .then((payload) => active && setLoaded(payload.candidate))
      .catch((requestError) => active && setError(requestError.message));
    return () => {
      active = false;
    };
  }, [candidateId, fromSearch]);

  const back = fromSearch
    ? <Link className="back-link" to={`/search/${fromSearch}`}><ArrowLeftIcon /> Back to results</Link>
    : <Link className="back-link" to="/"><ArrowLeftIcon /> New search</Link>;

  if (error) {
    return (
      <section className="details-page">
        {back}
        <p className="form-error" role="alert">{error}</p>
      </section>
    );
  }
  if (!loaded) return <p className="loading-state" role="status">Loading candidate…</p>;

  const scored = loaded.final_score != null;
  const criteria = loaded.search_criteria;
  const years = yearsParam !== null && Number(yearsParam) >= 0
    ? Number(yearsParam)
    : criteria?.minimum_experience;
  const candidate = scored && years != null ? rescore(loaded, years) : loaded;
  const scoreLabel = criteria
    ? `For this search: ${locationLabel(criteria.work_location)}, ${years}+ years`
    : 'For this search';

  const history = candidate.employment_history?.length
    ? candidate.employment_history
    : candidate.timeline_json || [];
  const profileUrl = candidate.linkedin_url || candidate.source_url;
  return (
    <article className="details-page" aria-labelledby="candidate-name">
      {back}

      <header className="profile-header panel">
        <div className="profile-identity">
          <span className="avatar avatar-large" aria-hidden="true">{initials(candidate.name)}</span>
          <div>
            <h1 id="candidate-name">{candidate.name}</h1>
            {candidate.headline && <p className="profile-headline">{candidate.headline}</p>}
            <p className="card-facts">
              <span>{candidate.work_location || 'Location not stated'}</span>
              <span>{formatYears(candidate.total_experience_years)}</span>
              <span>{candidate.current_company || 'Company not stated'}</span>
            </p>
          </div>
        </div>
        <div className="profile-actions">
          {scored && (
            <div className="score-labels">
              <ScoreTile score={candidate.final_score} label={candidate.recommendation} size="lg" />
              <span>{scoreLabel}</span>
            </div>
          )}
          {profileUrl && (
            <a className="button button-primary" href={profileUrl} target="_blank" rel="noreferrer">
              Open LinkedIn profile <ExternalIcon />
              <span className="visually-hidden"> (opens in a new tab)</span>
            </a>
          )}
        </div>
      </header>

      <div className="detail-grid">
        <div className="detail-main">
          <section className="panel section" aria-labelledby="about-title">
            <h2 id="about-title">About</h2>
            <p className={candidate.about ? 'prose preserve-lines' : 'muted-note'}>
              {candidate.about || 'No About section listed.'}
            </p>
          </section>
          <Assessment candidate={candidate} />
          <EmploymentHistory history={history} />
        </div>

        <aside className="detail-side">
          {scored && (
            <section className="panel section" aria-labelledby="score-title">
              <h2 id="score-title">Score breakdown</h2>
              <ScoreBreakdown candidate={candidate} />
              <p className="muted-note">
                Role fit is Gemini's 0–100 for {roleLabel(candidate.role_query)} and
                stays the same in every search. The final score adds this search's
                experience (35%) and location (15%), each met (100) or not (0), so it
                changes from search to search.
              </p>
            </section>
          )}

          <section className="panel section" aria-labelledby="skills-title">
            <h2 id="skills-title">Skills</h2>
            {candidate.skills?.length > 0
              ? <SkillChips skills={candidate.skills} />
              : <p className="muted-note">No skills listed.</p>}
          </section>

          {candidate.other_roles?.length > 0 && (
            <section className="panel section" aria-labelledby="other-title">
              <h2 id="other-title">Role fit for other roles</h2>
              <ul className="other-roles">
                {candidate.other_roles.map((role) => (
                  <li key={role.role_query}>
                    {role.search_id ? (
                      <Link to={`/search/${role.search_id}`}>{roleLabel(role.role_query)}</Link>
                    ) : (
                      <span>{roleLabel(role.role_query)}</span>
                    )}
                    <span className="role-fit">
                      role fit{' '}
                      <span className={`pill score-${scoreTone(role.ai_score)}`}>
                        {role.ai_score}
                      </span>
                      <span className="visually-hidden"> out of 100</span>
                    </span>
                  </li>
                ))}
              </ul>
              <p className="muted-note">
                Role fit only. The final score also depends on each search's location
                and years; open a role to see it.
              </p>
            </section>
          )}

          <p className="muted-note source-note">
            Source: {candidate.consent_source || 'not recorded'} · last seen {relativeTime(candidate.last_seen_at)}
            {profileUrl && (
              <a className="source-url" href={profileUrl} target="_blank" rel="noreferrer">
                {profileUrl}
              </a>
            )}
          </p>
        </aside>
      </div>
    </article>
  );
}

import { useEffect, useState } from 'react';
import { Link, useParams, useSearchParams } from 'react-router-dom';
import { apiRequest, applyTag, rejectCandidates, restoreCandidates, untag } from '../api.js';
import {
  AlertIcon,
  ArrowLeftIcon,
  Avatar,
  BanIcon,
  BriefcaseIcon,
  BuildingIcon,
  CheckCircleIcon,
  ExternalIcon,
  LinkedinIcon,
  MapPinIcon,
  RecommendationTag,
  RejectButton,
  ScoreBreakdown,
  ScoreRing,
  SkillChips,
  SparklesIcon,
  TagIcon,
  TagPicker,
  UndoIcon,
  XIcon,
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
    <section className="card section" aria-labelledby="history-title">
      <h2 id="history-title" className="section-title"><BriefcaseIcon /> Experience</h2>
      {!groups.length ? <p className="muted-note">No employment history listed.</p> : (
        <ol className="companies">
          {groups.map((group, groupIndex) => (
            <li className="company" key={`${group.key}-${groupIndex}`}>
              <span className="company-logo" aria-hidden="true">
                {(group.company || '?').trim().charAt(0).toUpperCase()}
              </span>
              <div className="company-body">
                <h3 className="company-name">{group.company || 'Company not stated'}</h3>
                <ol className="roles">
                  {group.roles.map((job, index) => (
                    <li className="role" key={`${job.role}-${job.start_date}-${index}`}>
                      <span className="role-dot" aria-hidden="true" />
                      <div>
                        <h4>{job.role || 'Role not stated'}</h4>
                        {(job.start_date || job.end_date || job.duration || job.location) && (
                          <p className="role-dates">
                            {formatRange(job.start_date, job.end_date)}
                            {job.duration && <span> · {job.duration}</span>}
                            {job.location && <span> · {job.location}</span>}
                          </p>
                        )}
                        {job.description && <p className="role-description">{job.description}</p>}
                      </div>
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
  if (!summary && !candidate.strengths?.length && !candidate.concerns?.length && !candidate.selection_reason) {
    return null;
  }
  return (
    <section className="card section ai-card" aria-labelledby="assessment-title">
      <div className="ai-card-head">
        <h2 id="assessment-title" className="section-title">
          <SparklesIcon /> AI assessment
        </h2>
        {candidate.role_query && <span className="ai-chip">Gemini · {roleLabel(candidate.role_query)}</span>}
      </div>
      {summary && <p className="prose">{summary}</p>}
      {candidate.selection_reason && (
        <div className="callout">
          <h3>Why shortlist</h3>
          <p>{candidate.selection_reason}</p>
        </div>
      )}
      <div className="pros-cons">
        {candidate.strengths?.length > 0 && (
          <div className="pros">
            <h3><CheckCircleIcon className="icon icon-sm" /> Strengths</h3>
            <ul className="points">
              {candidate.strengths.map((item) => <li key={item}>{item}</li>)}
            </ul>
          </div>
        )}
        {candidate.concerns?.length > 0 && (
          <div className="cons">
            <h3><AlertIcon className="icon icon-sm" /> Concerns</h3>
            <ul className="points">
              {candidate.concerns.map((item) => <li key={item}>{item}</li>)}
            </ul>
          </div>
        )}
      </div>
      {candidate.assessed_at && (
        <p className="muted-note">Assessed {relativeTime(candidate.assessed_at)} from the profile data only.</p>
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
    <section className="card section" aria-labelledby="recruiter-title">
      <h2 id="recruiter-title" className="section-title"><TagIcon /> Tags and status</h2>
      {candidate.tags?.length ? (
        <ul className="tag-list">
          {candidate.tags.map((tag) => (
            <li key={tag.id} className="tag-chip">
              <TagIcon className="icon icon-xs" /> {tag.name}
              <button
                className="icon-button" type="button" aria-label={`Remove tag ${tag.name}`}
                onClick={() => run(() => untag(tag.id, ids))}
              >
                <XIcon className="icon icon-xs" />
              </button>
            </li>
          ))}
        </ul>
      ) : (
        <p className="muted-note no-top">No tags yet.</p>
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
          <button
            className="button button-secondary button-sm" type="button"
            onClick={() => run(() => restoreCandidates(ids))}
          >
            <UndoIcon className="icon icon-sm" /> Restore
          </button>
        ) : (
          <RejectButton onReject={async (reason) => {
            await rejectCandidates(ids, reason);
            await onChanged();
          }} />
        )}
      </div>
      {error && <p className="form-error" role="alert">{error}</p>}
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
  const [allTags, setAllTags] = useState([]);
  const [error, setError] = useState('');
  const [reloadKey, setReloadKey] = useState(0);

  useEffect(() => {
    let active = true;
    const query = fromSearch ? `?search_id=${encodeURIComponent(fromSearch)}` : '';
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
  }, [candidateId, fromSearch, reloadKey]);

  const back = fromSearch
    ? <Link className="back-link" to={`/search/${fromSearch}`}><ArrowLeftIcon /> Back to results</Link>
    : <Link className="back-link" to="/candidate-bank"><ArrowLeftIcon /> Candidate Bank</Link>;

  if (error) {
    return (
      <section className="details-page">
        {back}
        <p className="form-error" role="alert">{error}</p>
      </section>
    );
  }
  if (!loaded) {
    return (
      <section className="details-page" aria-busy="true">
        <p className="visually-hidden" role="status">Loading candidate…</p>
        <span className="skeleton skeleton-hero" />
      </section>
    );
  }

  const scored = loaded.final_score != null;
  const criteria = loaded.search_criteria;
  const years = yearsParam !== null && Number(yearsParam) >= 0
    ? Number(yearsParam)
    : criteria?.minimum_experience;
  const candidate = scored && years != null ? rescore(loaded, years) : loaded;
  const scoreContext = criteria
    ? `${locationLabel(criteria.work_location)} · ${years}+ years`
    : 'This search';

  const history = candidate.employment_history?.length
    ? candidate.employment_history
    : candidate.timeline_json || [];
  const profileUrl = candidate.linkedin_url || candidate.source_url;
  return (
    <article className="details-page" aria-labelledby="candidate-name">
      {back}

      {candidate.rejected && (
        <div className="notice notice-warning" role="status">
          <BanIcon className="icon notice-icon" />
          <div>
            <h2>Rejected {relativeTime(candidate.rejected_at)}</h2>
            <p>
              {candidate.rejection_reason ? `Reason: ${candidate.rejection_reason}. ` : ''}
              Hidden from search results and the Candidate Bank until restored.
            </p>
          </div>
        </div>
      )}

      <header className="profile-hero">
        <div className="profile-hero-glow" aria-hidden="true" />
        <div className="profile-identity">
          <Avatar name={candidate.name} initials={initials(candidate.name)} size="xl" />
          <div className="profile-text">
            <h1 id="candidate-name">{candidate.name}</h1>
            {candidate.headline && <p className="profile-headline">{candidate.headline}</p>}
            <p className="profile-facts">
              <span><MapPinIcon className="icon icon-xs" /> {candidate.work_location || 'Location not stated'}</span>
              <span><BuildingIcon className="icon icon-xs" /> {formatYears(candidate.total_experience_years)}</span>
              {candidate.current_company && (
                <span><BriefcaseIcon className="icon icon-xs" /> {candidate.current_company}</span>
              )}
            </p>
            {profileUrl && (
              <a className="button button-light" href={profileUrl} target="_blank" rel="noreferrer">
                <LinkedinIcon /> View LinkedIn profile <ExternalIcon className="icon icon-xs" />
                <span className="visually-hidden"> (opens in a new tab)</span>
              </a>
            )}
          </div>
        </div>
        {scored && (
          <div className="profile-score">
            <ScoreRing
              score={candidate.final_score}
              size={128}
              stroke={10}
              caption="match"
              label={`Match score ${candidate.final_score} of 100`}
            />
            <RecommendationTag score={candidate.final_score}>{candidate.recommendation}</RecommendationTag>
            <span className="profile-score-context">{scoreContext}</span>
          </div>
        )}
      </header>

      <div className="detail-grid">
        <div className="detail-main">
          <Assessment candidate={candidate} />
          {candidate.about && (
            <section className="card section" aria-labelledby="about-title">
              <h2 id="about-title" className="section-title">About</h2>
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
            <section className="card section" aria-labelledby="score-title">
              <h2 id="score-title" className="section-title">Score breakdown</h2>
              <ScoreBreakdown candidate={candidate} />
              <p className="muted-note">
                Role fit is Gemini&apos;s 0–100 for {roleLabel(candidate.role_query)} and is the same in
                every search. Experience earns partial credit up to the minimum, and location counts
                when the person is in the searched city.
              </p>
            </section>
          )}

          <section className="card section" aria-labelledby="skills-title">
            <h2 id="skills-title" className="section-title">
              Skills {candidate.skills?.length > 0 && <span className="count-pill">{candidate.skills.length}</span>}
            </h2>
            {candidate.skills?.length > 0
              ? <SkillChips skills={candidate.skills} />
              : <p className="muted-note">No skills listed.</p>}
          </section>

          {candidate.other_roles?.length > 0 && (
            <section className="card section" aria-labelledby="other-title">
              <h2 id="other-title" className="section-title">Fit for other roles</h2>
              <ul className="other-roles">
                {candidate.other_roles.map((role) => (
                  <li key={role.role_query}>
                    {role.search_id ? (
                      <Link to={`/search/${role.search_id}`}>{roleLabel(role.role_query)}</Link>
                    ) : (
                      <span>{roleLabel(role.role_query)}</span>
                    )}
                    <span className={`pill score-${scoreTone(role.ai_score)}`}>
                      {role.ai_score}
                      <span className="visually-hidden"> role fit out of 100</span>
                    </span>
                  </li>
                ))}
              </ul>
              <p className="muted-note">Role fit only; open a role to see its full match score.</p>
            </section>
          )}

          <p className="source-note">
            Source: {candidate.consent_source || 'not recorded'} · last seen {relativeTime(candidate.last_seen_at)}
          </p>
        </aside>
      </div>
    </article>
  );
}

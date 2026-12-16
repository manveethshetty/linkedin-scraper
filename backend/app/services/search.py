import hashlib
import json
import math
import os
import re
from datetime import datetime, timezone
from urllib.parse import urlsplit, urlunsplit

from ..extensions import db
from ..models import BlockedProfile, Candidate, RoleScore, Search
from .candidate_source import search_candidates
from .gemini import assess_role_match


class CandidateDataError(Exception):
    pass


def validate_criteria(payload):
    if not isinstance(payload, dict):
        raise ValueError("Request body must be a JSON object.")

    role = payload.get("technical_role")
    location = payload.get("work_location")
    experience = payload.get("minimum_experience")

    if not isinstance(role, str) or not role.strip():
        raise ValueError("technical_role is required.")
    if location not in {"Mangaluru", "Udupi", "Both"}:
        raise ValueError("work_location must be Mangaluru, Udupi, or Both.")
    if isinstance(experience, bool) or not isinstance(experience, (int, float)):
        raise ValueError("minimum_experience must be a number.")
    if not math.isfinite(experience) or experience < 0:
        raise ValueError("minimum_experience must be a non-negative number.")

    return {
        "technical_role": role.strip(),
        "minimum_experience": float(experience),
        "work_location": location,
    }


# Part of every assessment fingerprint: raise it when the Gemini prompt or
# schema changes so stored scores are recomputed on the next run.
ASSESSMENT_VERSION = 2


def normalize_role_query(technical_role):
    """'  Data  Analyst ' -> 'data analyst': the role key in role_scores."""
    return " ".join(str(technical_role).split()).casefold()


def criteria_fingerprint(criteria):
    """Identity of a saved search: role and location only.

    What is scraped depends only on these two; minimum experience is a filter
    applied to the results, so it is not part of the identity.
    """
    stable = {
        "role_query": normalize_role_query(criteria["technical_role"]),
        "work_location": criteria["work_location"],
    }
    return hashlib.sha256(
        json.dumps(stable, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def normalize_source_url(source_url):
    if not isinstance(source_url, str) or not source_url.strip():
        raise CandidateDataError("Every candidate must include source_url.")

    try:
        parsed = urlsplit(source_url.strip())
    except ValueError as error:
        raise CandidateDataError("Candidate source_url is invalid.") from error
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
        raise CandidateDataError("Candidate source_url must be an absolute HTTP(S) URL.")
    if parsed.username or parsed.password:
        raise CandidateDataError("Candidate source_url must not contain credentials.")

    hostname = parsed.hostname.lower()
    is_linkedin = hostname in {"linkedin.com", "www.linkedin.com"}
    if hostname == "linkedin.com":
        hostname = "www.linkedin.com"

    try:
        port = parsed.port
    except ValueError as error:
        raise CandidateDataError("Candidate source_url contains an invalid port.") from error

    netloc = hostname
    if port and not (
        (parsed.scheme.lower() == "https" and port == 443)
        or (parsed.scheme.lower() == "http" and port == 80)
    ):
        netloc = f"{netloc}:{port}"

    path = parsed.path.rstrip("/")
    if is_linkedin and re.match(r"^/in/", path, re.IGNORECASE):
        path = path.lower()

    scheme = "https" if is_linkedin else parsed.scheme.lower()
    return urlunsplit((scheme, netloc, path, "", ""))


MEMBER_ID_PATTERN = re.compile(r"^AC[A-Za-z0-9_-]{20,}$")


def linkedin_member_id(value):
    """LinkedIn's internal member id ("ACwAA..."), or None."""
    if isinstance(value, str) and MEMBER_ID_PATTERN.match(value.strip()):
        return value.strip()
    return None


def member_id_url(member_id):
    """The normalized profile URL that search APIs give for a member id."""
    return normalize_source_url(f"https://www.linkedin.com/in/{member_id}")


def profile_url_hash(profile_url):
    """SHA-256 of the normalized URL; search.py computes the same value."""
    return hashlib.sha256(
        normalize_source_url(profile_url).encode("utf-8")
    ).hexdigest()


def assessment_fingerprint(role_query, candidate_payload):
    return hashlib.sha256(
        json.dumps(
            {
                "version": ASSESSMENT_VERSION,
                "role_query": role_query,
                "candidate": candidate_payload,
            },
            sort_keys=True,
            ensure_ascii=False,
            default=str,
        ).encode("utf-8")
    ).hexdigest()


def normalize_candidate(record):
    if not isinstance(record, dict):
        raise CandidateDataError("Candidate API records must be JSON objects.")

    name = record.get("name")
    source_url = record.get("source_url")
    if not isinstance(name, str) or not name.strip():
        raise CandidateDataError("Every candidate must include a name.")

    normalized_url = normalize_source_url(source_url)
    experience = record.get("total_experience_years")
    if experience is not None:
        if isinstance(experience, bool) or not isinstance(experience, (int, float)):
            raise CandidateDataError(
                "total_experience_years must be a number or null."
            )
        if not math.isfinite(experience) or experience < 0:
            raise CandidateDataError(
                "total_experience_years must be a non-negative number or null."
            )

    history = record.get("employment_history", [])
    if not isinstance(history, list):
        raise CandidateDataError("employment_history must be an array.")

    normalized_history = []
    for item in history:
        if not isinstance(item, dict):
            raise CandidateDataError("Employment history entries must be objects.")
        start_date = _optional_month(item.get("start_date"))
        end_date = _optional_month(item.get("end_date"))
        normalized_history.append(
            {
                "company": _optional_text(item.get("company")),
                "role": _optional_text(item.get("role")),
                "start_date": start_date,
                "end_date": end_date,
                "duration": _optional_text(item.get("duration")),
                "location": _optional_text(item.get("location")),
                "description": _optional_text(item.get("description")),
            }
        )

    current_role = _optional_text(record.get("current_role"))
    return {
        "name": name.strip(),
        "headline": _optional_text(record.get("headline")) or current_role,
        "about": _optional_text(record.get("about")),
        "source_url": source_url.strip(),
        "consent_source": _optional_text(record.get("consent_source")),
        "skills": _string_list(record.get("skills", []), "skills"),
        "linkedin_url": normalized_url,
        "current_company": _optional_text(record.get("current_company")),
        "current_role": current_role,
        "total_experience_years": (
            float(experience) if experience is not None else None
        ),
        "work_location": _optional_text(record.get("work_location")),
        "employment_history": normalized_history,
    }


def _string_list(value, field):
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise CandidateDataError(f"{field} must be an array of strings.")
    return list(dict.fromkeys(item.strip() for item in value if item.strip()))


def _optional_text(value):
    if value is None:
        return None
    if not isinstance(value, str):
        raise CandidateDataError("Candidate text fields must be strings or null.")
    return value.strip() or None


def _optional_month(value):
    month = _optional_text(value)
    if month is not None and not re.fullmatch(
        r"\d{4}-(0[1-9]|1[0-2])", month
    ):
        raise CandidateDataError(
            "Employment start_date and end_date must use YYYY-MM or null."
        )
    return month


def _location_matches(candidate_location, requested_location):
    if not candidate_location:
        return False

    normalized = candidate_location.casefold()
    has_mangaluru = bool(
        re.search(r"\b(mangaluru|mangalore)\b", normalized)
    )
    has_udupi = bool(re.search(r"\budupi\b", normalized))

    if requested_location == "Mangaluru":
        return has_mangaluru
    if requested_location == "Udupi":
        return has_udupi
    return has_mangaluru or has_udupi


def experience_credit(years, minimum_years):
    """Partial credit: the share of the minimum a person has, capped at 100.

    3.2 years against a 4-year minimum gives 80. Unknown years give 0, and
    a 0-year minimum is met by anyone whose years are known.
    frontend/src/format.js (experienceCredit) mirrors this.
    """
    if years is None:
        return 0
    if minimum_years <= 0 or years >= minimum_years:
        return 100
    return max(0, min(100, round(years / minimum_years * 100)))


def score_candidate(candidate, criteria, assessment):
    role_match = assessment["role_match"]
    experience_match = experience_credit(
        candidate["total_experience_years"], criteria["minimum_experience"]
    )
    location_match = int(
        _location_matches(candidate["work_location"], criteria["work_location"])
    ) * 100
    final_score = round(
        role_match * 0.50 + experience_match * 0.35 + location_match * 0.15
    )

    if final_score >= 80:
        recommendation = "Highly Recommended"
    elif final_score >= 60:
        recommendation = "Recommended"
    elif final_score >= 40:
        recommendation = "Consider"
    else:
        recommendation = "Low Match"

    return {
        "role_match": role_match,
        "experience_match": experience_match,
        "location_match": location_match,
        "final_score": final_score,
        "recommendation": recommendation,
    }


def get_or_create_search(criteria):
    fingerprint = criteria_fingerprint(criteria)
    search = Search.query.filter_by(criteria_hash=fingerprint).first()
    if search:
        # The newest experience value becomes the results page's default filter.
        if search.minimum_experience != criteria["minimum_experience"]:
            search.minimum_experience = criteria["minimum_experience"]
            db.session.commit()
        return search

    search = Search(
        criteria_hash=fingerprint,
        technical_role=criteria["technical_role"],
        minimum_experience=criteria["minimum_experience"],
        work_location=criteria["work_location"],
    )
    db.session.add(search)
    db.session.commit()
    return search


CANDIDATE_FIELDS = (
    "name",
    "headline",
    "about",
    "source_url",
    "consent_source",
    "skills",
    "current_company",
    "current_role",
    "total_experience_years",
    "work_location",
    "employment_history",
)
# What Gemini sees. The name is shown to the recruiter but never affects it.
ASSESSED_FIELDS = (
    "headline",
    "about",
    "skills",
    "current_role",
    "current_company",
    "total_experience_years",
    "work_location",
    "employment_history",
)


def max_stored_assessments_per_run():
    """MAX_STORED_ASSESSMENTS_PER_RUN: Gemini calls for already-stored people."""
    raw = os.getenv("MAX_STORED_ASSESSMENTS_PER_RUN", "").strip()
    try:
        return max(0, int(raw))
    except ValueError:
        return 30


def search_criteria(search):
    return {
        "technical_role": search.technical_role,
        "minimum_experience": search.minimum_experience,
        "work_location": search.work_location,
    }


def _candidate_record(candidate):
    return {
        "linkedin_url": candidate.linkedin_url,
        **{key: getattr(candidate, key) for key in CANDIDATE_FIELDS},
    }


def execute_saved_search(search, on_progress=None):
    criteria = search_criteria(search)
    role_query = normalize_role_query(search.technical_role)

    known_profile_urls = []
    public_url_for_member_url = {}
    for profile_url, member_id in Candidate.query.with_entities(
        Candidate.linkedin_url, Candidate.linkedin_member_id
    ).all():
        known_profile_urls.append(profile_url)
        if member_id:
            # API searches name people by member id; both forms mean "stored".
            member_url = member_id_url(member_id)
            known_profile_urls.append(member_url)
            public_url_for_member_url[member_url] = profile_url
    blocked_hashes = {
        url_hash for (url_hash,) in BlockedProfile.query.with_entities(
            BlockedProfile.url_hash
        ).all()
    }
    source_result = search_candidates(
        criteria,
        known_profile_urls,
        sorted(blocked_hashes),
        on_progress=on_progress,
    )
    if isinstance(source_result, dict):
        supplied_records = source_result.get("candidates", [])
        discovered_known_urls = source_result.get("known_profile_urls", [])
    else:
        supplied_records = source_result
        discovered_known_urls = []
    if not isinstance(supplied_records, list) or not all(
        isinstance(record, dict) for record in supplied_records
    ):
        raise CandidateDataError("Candidate source returned an invalid record list.")
    if not isinstance(discovered_known_urls, list) or not all(
        isinstance(url, str) for url in discovered_known_urls
    ):
        raise CandidateDataError("Candidate source returned invalid known profile URLs.")

    # 1. Upsert everyone the scraper returned into candidates, by linkedin_url.
    # Commit each valid profile so a bad record later in the batch cannot
    # discard candidates the scraper already finished processing.
    relevant_urls = set()
    for record in supplied_records:
        candidate_data = normalize_candidate(record)
        url = candidate_data["linkedin_url"]
        member_id = linkedin_member_id(record.get("linkedin_member_id"))
        if profile_url_hash(url) in blocked_hashes or (
            member_id and profile_url_hash(member_id_url(member_id)) in blocked_hashes
        ):
            continue
        relevant_urls.add(url)
        candidate = Candidate.query.filter_by(linkedin_url=url).one_or_none()
        if candidate is None:
            candidate = Candidate(**candidate_data)
            db.session.add(candidate)
        else:
            for key, value in candidate_data.items():
                if key != "linkedin_url":
                    setattr(candidate, key, value)
        if member_id:
            candidate.linkedin_member_id = member_id
        candidate.last_seen_at = datetime.now(timezone.utc)
        db.session.commit()

    # 2. Make sure every candidate relevant to this role has a current score:
    # the ones just scraped, known ones met again in the results, and anyone
    # already scored for the role whose profile changed since.
    for url in discovered_known_urls:
        url = normalize_source_url(url)
        relevant_urls.add(public_url_for_member_url.get(url, url))
    existing_scores = {
        score.linkedin_url: score
        for score in RoleScore.query.filter_by(role_query=role_query).all()
    }
    relevant_urls.update(existing_scores)
    candidates = (
        Candidate.query.filter(Candidate.linkedin_url.in_(relevant_urls))
        .order_by(Candidate.created_at.asc())
        .all()
        if relevant_urls
        else []
    )
    candidates = [
        candidate
        for candidate in candidates
        if profile_url_hash(candidate.linkedin_url) not in blocked_hashes
    ]

    pending = []
    for candidate in candidates:
        assessed_payload = {key: getattr(candidate, key) for key in ASSESSED_FIELDS}
        fingerprint = assessment_fingerprint(role_query, assessed_payload)
        score = existing_scores.get(candidate.linkedin_url)
        if score is None or score.input_fingerprint != fingerprint:
            pending.append((candidate, score, fingerprint, None))

    # 3. People already stored from other searches (another role) who were
    # never scored for this role: Gemini only, no LinkedIn visit. Capped per
    # run, oldest-seen first; the rest are scored on later runs.
    limit = max_stored_assessments_per_run()
    stored = []
    if limit:
        # relevant_urls already holds everyone scored for this role.
        query = Candidate.query
        if relevant_urls:
            query = query.filter(~Candidate.linkedin_url.in_(relevant_urls))
        others = query.order_by(
            Candidate.last_seen_at.asc(), Candidate.created_at.asc()
        ).all()
        stored = [
            candidate
            for candidate in others
            if _location_matches(candidate.work_location, criteria["work_location"])
            and profile_url_hash(candidate.linkedin_url) not in blocked_hashes
        ][:limit]
    for position, candidate in enumerate(stored, start=1):
        assessed_payload = {key: getattr(candidate, key) for key in ASSESSED_FIELDS}
        fingerprint = assessment_fingerprint(role_query, assessed_payload)
        message = (
            f"Scoring stored candidates for {role_query}: {position} of {len(stored)}"
        )
        pending.append((candidate, None, fingerprint, message))

    scraped_total = sum(1 for item in pending if item[3] is None)
    if on_progress and not pending:
        on_progress("Everyone is already assessed for this role",
                    stage="assess", done=0, total=0, stats={"assessed": 0})
    for position, (candidate, score, fingerprint, message) in enumerate(
        pending, start=1
    ):
        if on_progress:
            on_progress(
                message
                or f"Assessing candidate {position} of {scraped_total} with Gemini",
                stage="assess",
                done=position - 1,
                total=len(pending),
                stats={"current_name": candidate.name},
            )
        candidate_payload = {
            key: getattr(candidate, key) for key in ("name", *ASSESSED_FIELDS)
        }
        assessment = assess_role_match(search.technical_role, candidate_payload)
        if score is None:
            score = RoleScore(linkedin_url=candidate.linkedin_url, role_query=role_query)
            db.session.add(score)
        score.ai_score = (
            assessment["score"] if "score" in assessment else assessment["role_match"]
        )
        score.ai_summary = assessment.get("ai_summary", assessment.get("summary", ""))
        score.strengths = assessment.get("strengths", [])
        score.concerns = assessment.get("concerns", [])
        score.selection_reason = assessment.get("selection_reason", "")
        score.timeline_json = assessment.get(
            "timeline_json", candidate.employment_history or []
        )
        score.input_fingerprint = fingerprint
        score.assessed_at = datetime.now(timezone.utc)
        # Commit each assessment so a Gemini failure later in the run keeps
        # the work already done; the next run skips these candidates.
        db.session.commit()
        if on_progress:
            on_progress(None, stage="assess", done=position, total=len(pending),
                        stats={"assessed": position})

    search.last_run_at = datetime.now(timezone.utc)
    db.session.commit()

    return search_results(search)


def min_role_fit():
    """MIN_ROLE_FIT: results hide people Gemini rates below this for the role.

    Hidden people stay stored, so the scraper still skips them and they can be
    scored for other roles.
    """
    raw = os.getenv("MIN_ROLE_FIT", "").strip()
    try:
        return max(0, min(int(raw), 100))
    except ValueError:
        return 50


def hidden_count(search):
    """People scored for the search's role but below the role-fit cutoff."""
    return RoleScore.query.filter(
        RoleScore.role_query == normalize_role_query(search.technical_role),
        RoleScore.ai_score < min_role_fit(),
    ).count()


def search_results(search, include_hidden=False):
    """People scored for the search's role, ranked for its criteria.

    Role fit below MIN_ROLE_FIT is left out unless include_hidden is set.
    """
    criteria = search_criteria(search)
    query = RoleScore.query.join(Candidate).filter(
        RoleScore.role_query == normalize_role_query(search.technical_role)
    )
    if not include_hidden:
        query = query.filter(RoleScore.ai_score >= min_role_fit())
    scores = query.all()
    results = [serialize_result(score.candidate, score, criteria) for score in scores]
    results.sort(
        key=lambda item: (item["final_score"], item["role_match"]), reverse=True
    )
    return results


def serialize_candidate(candidate):
    return {
        "candidate_id": candidate.id,
        **{key: getattr(candidate, key) for key in CANDIDATE_FIELDS},
        "skills": candidate.skills or [],
        "employment_history": candidate.employment_history or [],
        "last_seen_at": candidate.last_seen_at.isoformat(),
    }


def serialize_score(candidate, score, criteria):
    """The score fields of one role assessment, measured against criteria."""
    scores = score_candidate(
        {
            "total_experience_years": candidate.total_experience_years,
            "work_location": candidate.work_location,
        },
        criteria,
        {"role_match": score.ai_score},
    )
    return {
        **scores,
        "role_query": score.role_query,
        "strengths": score.strengths or [],
        "concerns": score.concerns or [],
        "selection_reason": score.selection_reason or "",
        "summary": score.ai_summary,
        "ai_score": score.ai_score,
        "ai_summary": score.ai_summary,
        "timeline_json": score.timeline_json or [],
        "assessed_at": score.assessed_at.isoformat() if score.assessed_at else None,
    }


def serialize_result(candidate, score, criteria):
    return {
        **serialize_candidate(candidate),
        **serialize_score(candidate, score, criteria),
    }

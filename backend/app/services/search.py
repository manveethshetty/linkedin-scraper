import hashlib
import json
import math
import re
from datetime import datetime, timezone
from urllib.parse import urlsplit, urlunsplit

from ..extensions import db
from ..models import BlockedProfile, Candidate, Search, SearchCandidate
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


def criteria_fingerprint(criteria):
    stable = {
        "technical_role": criteria["technical_role"].strip().casefold(),
        "minimum_experience": criteria["minimum_experience"],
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


def profile_url_hash(profile_url):
    """SHA-256 of the normalized URL; search.py computes the same value."""
    return hashlib.sha256(
        normalize_source_url(profile_url).encode("utf-8")
    ).hexdigest()


def assessment_fingerprint(technical_role, candidate_payload):
    return hashlib.sha256(
        json.dumps(
            {"technical_role": technical_role, "candidate": candidate_payload},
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
        "normalized_source_url": normalized_url,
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


def score_candidate(candidate, criteria, assessment):
    role_match = assessment["role_match"]
    experience_match = int(
        candidate["total_experience_years"] is not None
        and candidate["total_experience_years"] >= criteria["minimum_experience"]
    ) * 100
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


def execute_saved_search(search, on_progress=None):
    criteria = {
        "technical_role": search.technical_role,
        "minimum_experience": search.minimum_experience,
        "work_location": search.work_location,
    }

    existing_candidates = (
        Candidate.query.join(SearchCandidate)
        .filter(SearchCandidate.search_id == search.id)
        .all()
    )
    known_profile_urls = [
        profile_url
        for (profile_url,) in Candidate.query.with_entities(
            Candidate.normalized_source_url
        ).all()
    ]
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

    candidates_by_url = {}
    for record in supplied_records:
        candidate_data = normalize_candidate(record)
        if profile_url_hash(candidate_data["normalized_source_url"]) in blocked_hashes:
            continue
        candidates_by_url[candidate_data["normalized_source_url"]] = candidate_data

    discovered_urls = {
        normalize_source_url(url) for url in discovered_known_urls
    }
    known_candidates = Candidate.query.filter(
        Candidate.normalized_source_url.in_(discovered_urls)
    ).all() if discovered_urls else []
    candidates_to_reuse = {
        candidate.id: candidate
        for candidate in [*known_candidates, *existing_candidates]
    }
    for candidate in candidates_to_reuse.values():
        candidates_by_url.setdefault(
            candidate.normalized_source_url,
            {
                "name": candidate.name,
                "headline": candidate.headline,
                "about": candidate.about,
                "source_url": candidate.source_url,
                "consent_source": candidate.consent_source,
                "skills": candidate.skills or [],
                "normalized_source_url": candidate.normalized_source_url,
                "current_company": candidate.current_company,
                "current_role": candidate.current_role,
                "total_experience_years": candidate.total_experience_years,
                "work_location": candidate.work_location,
                "employment_history": candidate.employment_history or [],
            },
        )

    updated_candidates = []
    for candidate_data in candidates_by_url.values():
        candidate = Candidate.query.filter_by(
            normalized_source_url=candidate_data["normalized_source_url"]
        ).one_or_none()
        if candidate is None:
            candidate = Candidate(
                normalized_source_url=candidate_data["normalized_source_url"],
                **{
                    key: value
                    for key, value in candidate_data.items()
                    if key != "normalized_source_url"
                },
            )
            db.session.add(candidate)
        else:
            for key, value in candidate_data.items():
                if key != "normalized_source_url":
                    setattr(candidate, key, value)
        candidate.last_seen_at = datetime.now(timezone.utc)
        db.session.flush()
        updated_candidates.append((candidate, candidate_data))

    db.session.commit()

    existing_results = {
        result.candidate_id: result
        for result in SearchCandidate.query.filter_by(search_id=search.id).all()
    }
    results = []
    total = len(updated_candidates)
    for position, (candidate, candidate_data) in enumerate(updated_candidates, start=1):
        candidate_payload = {
            key: getattr(candidate, key)
            for key in (
                "name",
                "headline",
                "about",
                "skills",
                "current_role",
                "current_company",
                "total_experience_years",
                "work_location",
                "employment_history",
            )
        }
        # name is shown to the recruiter but never affects the assessment.
        assessed_payload = {
            key: value for key, value in candidate_payload.items() if key != "name"
        }
        fingerprint = assessment_fingerprint(
            criteria["technical_role"], assessed_payload
        )
        result = existing_results.get(candidate.id)
        if result is not None and result.input_fingerprint == fingerprint:
            results.append(result)
            continue

        if on_progress:
            on_progress(f"Assessing candidate {position} of {total} with Gemini")
        assessment = assess_role_match(criteria["technical_role"], candidate_payload)
        scores = score_candidate(candidate_data, criteria, assessment)
        if result is None:
            result = SearchCandidate(search_id=search.id, candidate_id=candidate.id)
            db.session.add(result)
        for key, value in scores.items():
            setattr(result, key, value)
        result.strengths = assessment["strengths"]
        result.concerns = assessment["concerns"]
        result.selection_reason = assessment["selection_reason"]
        result.summary = assessment["summary"]
        result.ai_score = assessment.get("score", assessment["role_match"])
        result.ai_summary = assessment.get("ai_summary", assessment["summary"])
        result.timeline_json = assessment.get(
            "timeline_json", candidate.employment_history or []
        )
        result.input_fingerprint = fingerprint
        result.assessed_at = datetime.now(timezone.utc)
        # Commit each assessment so a Gemini failure later in the run keeps
        # the work already done; the next run skips these candidates.
        db.session.commit()
        results.append(result)

    search.last_run_at = datetime.now(timezone.utc)
    db.session.commit()

    return sorted(results, key=lambda item: item.final_score, reverse=True)


def serialize_result(result):
    candidate = result.candidate
    return {
        "candidate_id": candidate.id,
        "name": candidate.name,
        "headline": candidate.headline,
        "about": candidate.about,
        "source_url": candidate.source_url,
        "consent_source": candidate.consent_source,
        "skills": candidate.skills,
        "current_company": candidate.current_company,
        "current_role": candidate.current_role,
        "total_experience_years": candidate.total_experience_years,
        "work_location": candidate.work_location,
        "employment_history": candidate.employment_history,
        "last_seen_at": candidate.last_seen_at.isoformat(),
        "role_match": result.role_match,
        "experience_match": result.experience_match,
        "location_match": result.location_match,
        "final_score": result.final_score,
        "recommendation": result.recommendation,
        "strengths": result.strengths,
        "concerns": result.concerns,
        "selection_reason": result.selection_reason,
        "summary": result.summary,
        "ai_score": result.ai_score,
        "ai_summary": result.ai_summary,
        "timeline_json": result.timeline_json,
    }

import hmac
import os

from flask import Blueprint, current_app, jsonify, request

from .extensions import db
from .models import BlockedProfile, Candidate, Search, SearchCandidate, SearchRun
from .services.privacy import remove_candidate_artifacts
from .services.runs import (
    enqueue_search_run,
    latest_run,
    serialize_run,
    verification_pending,
)
from .services.search import (
    get_or_create_search,
    profile_url_hash,
    serialize_result,
    validate_criteria,
)

api = Blueprint("api", __name__, url_prefix="/api")


def _error(message, status):
    return jsonify({"error": message}), status


def _authorize_internal_request():
    expected_token = os.getenv("INTERNAL_API_TOKEN", "")
    provided_token = request.headers.get("Authorization", "")
    if not expected_token:
        return _error("INTERNAL_API_TOKEN is not configured.", 503)
    if not hmac.compare_digest(provided_token, f"Bearer {expected_token}"):
        return _error("Unauthorized.", 401)
    return None


def _search_results(search):
    results = SearchCandidate.query.filter_by(search_id=search.id).all()
    results.sort(key=lambda result: result.final_score, reverse=True)
    return [serialize_result(result) for result in results]


@api.post("/search")
def create_search():
    return _run_search_request()


@api.post("/internal/search")
def internal_search():
    authorization_error = _authorize_internal_request()
    if authorization_error:
        return authorization_error
    return _run_search_request()


def _criteria(search):
    return {
        "technical_role": search.technical_role,
        "minimum_experience": search.minimum_experience,
        "work_location": search.work_location,
    }


def _run_search_request():
    try:
        criteria = validate_criteria(request.get_json(silent=True))
    except ValueError as error:
        return _error(str(error), 400)

    try:
        search = get_or_create_search(criteria)
        run, _ = enqueue_search_run(current_app._get_current_object(), search)
    except Exception:
        db.session.rollback()
        api.logger.exception("Could not start the candidate search.")
        return _error("Could not start the candidate search.", 500)

    # The scrape runs in the background; clients poll
    # GET /api/search/<search_id>/candidates for the run status.
    status_code = 202 if run.status in SearchRun.ACTIVE_STATUSES else 200
    return (
        jsonify(
            {
                "search_id": search.id,
                "criteria": criteria,
                "run": serialize_run(run),
                "candidates": _search_results(search),
            }
        ),
        status_code,
    )


@api.get("/search/<search_id>/candidates")
def get_search_candidates(search_id):
    search = db.session.get(Search, search_id)
    if search is None:
        return _error("Search not found.", 404)
    return jsonify(
        {
            "search_id": search.id,
            "criteria": _criteria(search),
            "run": serialize_run(latest_run(search.id)),
            "candidates": _search_results(search),
        }
    )


@api.get("/candidates/<candidate_id>")
def get_candidate(candidate_id):
    candidate = db.session.get(Candidate, candidate_id)
    if candidate is None:
        return _error("Candidate not found.", 404)

    latest_result = (
        SearchCandidate.query.join(Search)
        .filter(SearchCandidate.candidate_id == candidate.id)
        .order_by(Search.last_run_at.desc(), Search.created_at.desc())
        .first()
    )

    details = {
        "candidate_id": candidate.id,
        "name": candidate.name,
        "headline": candidate.headline,
        "about": candidate.about,
        "source_url": candidate.source_url,
        "consent_source": candidate.consent_source,
        "skills": candidate.skills or [],
        "current_company": candidate.current_company,
        "current_role": candidate.current_role,
        "total_experience_years": candidate.total_experience_years,
        "work_location": candidate.work_location,
        "employment_history": candidate.employment_history,
        "last_seen_at": candidate.last_seen_at.isoformat(),
    }
    if latest_result:
        details.update(
            {
                "final_score": latest_result.final_score,
                "recommendation": latest_result.recommendation,
                "role_match": latest_result.role_match,
                "experience_match": latest_result.experience_match,
                "location_match": latest_result.location_match,
                "summary": latest_result.summary,
                "ai_score": latest_result.ai_score,
                "ai_summary": latest_result.ai_summary,
                "timeline_json": latest_result.timeline_json,
                "strengths": latest_result.strengths,
                "concerns": latest_result.concerns,
                "selection_reason": latest_result.selection_reason,
            }
        )
    else:
        details.update(
            {
                "final_score": None,
                "recommendation": None,
                "role_match": None,
                "experience_match": None,
                "location_match": None,
                "summary": "",
                "ai_score": None,
                "ai_summary": "",
                "timeline_json": [],
                "strengths": [],
                "concerns": [],
                "selection_reason": "",
            }
        )

    return jsonify({"candidate": details})


@api.post("/internal/daily-search")
def daily_search():
    authorization_error = _authorize_internal_request()
    if authorization_error:
        return authorization_error

    if verification_pending():
        # Unattended runs wait until a person has cleared the LinkedIn check
        # and started a search from the frontend.
        return _error(
            "LinkedIn verification is required. Complete it, then start a search "
            "from the frontend; daily searches resume after that.",
            409,
        )

    app = current_app._get_current_object()
    queued, already_active = [], []
    for search in Search.query.order_by(Search.created_at.asc()).all():
        run, created = enqueue_search_run(app, search)
        entry = {"search_id": search.id, "run": serialize_run(run)}
        (queued if created else already_active).append(entry)

    return (
        jsonify({"queued": queued, "already_active": already_active}),
        202,
    )


@api.delete("/internal/candidates/<candidate_id>")
def delete_candidate(candidate_id):
    authorization_error = _authorize_internal_request()
    if authorization_error:
        return authorization_error

    candidate = db.session.get(Candidate, candidate_id)
    if candidate is None:
        return _error("Candidate not found.", 404)

    try:
        remove_candidate_artifacts(candidate.normalized_source_url)
    except (OSError, ValueError):
        api.logger.exception("Could not remove generated candidate artifacts.")
        return _error("Could not remove candidate data from generated files.", 500)

    url_hash = profile_url_hash(candidate.normalized_source_url)
    if db.session.get(BlockedProfile, url_hash) is None:
        db.session.add(BlockedProfile(url_hash=url_hash))
    db.session.delete(candidate)
    db.session.commit()
    return jsonify({"deleted": True, "candidate_id": candidate_id})

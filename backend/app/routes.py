import hmac
import os

from flask import Blueprint, jsonify, request

from .extensions import db
from .models import Candidate, Search, SearchCandidate
from .services.candidate_source import CandidateSourceError
from .services.gemini import GeminiServiceError
from .services.privacy import remove_candidate_artifacts
from .services.search import (
    CandidateDataError,
    execute_saved_search,
    get_or_create_search,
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


def _run_search_request():
    try:
        criteria = validate_criteria(request.get_json(silent=True))
    except ValueError as error:
        return _error(str(error), 400)

    try:
        search = get_or_create_search(criteria)
        results = execute_saved_search(search)
    except CandidateSourceError as error:
        db.session.rollback()
        return _error(str(error), 502)
    except GeminiServiceError as error:
        db.session.rollback()
        return _error(str(error), 502)
    except CandidateDataError as error:
        db.session.rollback()
        return _error(str(error), 502)
    except Exception:
        db.session.rollback()
        api.logger.exception("Candidate search failed.")
        return _error("Candidate search failed due to a server error.", 500)

    return jsonify(
        {
            "search_id": search.id,
            "criteria": criteria,
            "candidates": [
                serialize_result(result)
                for result in sorted(
                    results, key=lambda item: item.final_score, reverse=True
                )
            ],
        }
    )


@api.get("/search/<search_id>/candidates")
def get_search_candidates(search_id):
    search = db.session.get(Search, search_id)
    if search is None:
        return _error("Search not found.", 404)
    return jsonify(
        {
            "search_id": search.id,
            "criteria": {
                "technical_role": search.technical_role,
                "minimum_experience": search.minimum_experience,
                "work_location": search.work_location,
            },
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

    searches = Search.query.order_by(Search.created_at.asc()).all()
    completed = []
    failures = []

    for search in searches:
        try:
            results = execute_saved_search(search)
            completed.append(
                {"search_id": search.id, "candidate_count": len(results)}
            )
        except (CandidateSourceError, GeminiServiceError, CandidateDataError) as error:
            db.session.rollback()
            failures.append({"search_id": search.id, "error": str(error)})
        except Exception:
            db.session.rollback()
            api.logger.exception("Daily search failed for %s.", search.id)
            failures.append(
                {"search_id": search.id, "error": "Internal search error."}
            )

    status = 502 if failures else 200
    return (
        jsonify(
            {
                "completed": completed,
                "failures": failures,
                "processed_searches": len(completed) + len(failures),
            }
        ),
        status,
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

    db.session.delete(candidate)
    db.session.commit()
    return jsonify({"deleted": True, "candidate_id": candidate_id})

import hmac
import os

from flask import Blueprint, current_app, jsonify, request

from .extensions import db
from sqlalchemy import func, inspect, text

from .models import BlockedProfile, Candidate, RoleScore, RoleScreening, Search, SearchRun
from .services.candidate_bank import (
    BankRequestError,
    bank_listing,
    create_tag,
    delete_tag,
    list_tags,
    reject_candidates,
    restore_candidates,
    tag_candidates,
)
from .services.gemini import GeminiServiceError, suggest_titles
from .services.privacy import remove_candidate_artifacts
from .services.role_master import (
    RoleError,
    RoleNotFound,
    create_role,
    list_roles,
    set_archived,
    update_role,
)
from .services.runs import active_run, enqueue_search_run, latest_run, serialize_run
from .services.scraper_status import scraper_status
from .services.search import (
    get_or_create_search,
    member_id_url,
    normalize_role_query,
    profile_url_hash,
    search_criteria,
    search_results,
    hidden_count,
    min_role_fit,
    rejected_count,
    score_candidate,
    serialize_candidate,
    serialize_score,
    validate_criteria,
    validate_profiles_to_fetch,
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


@api.post("/search")
def create_search():
    payload = request.get_json(silent=True)
    try:
        criteria = validate_criteria(payload)
        profiles_to_fetch = validate_profiles_to_fetch(payload)
    except ValueError as error:
        return _error(str(error), 400)

    try:
        search = get_or_create_search(criteria)
        run, _ = enqueue_search_run(
            current_app._get_current_object(), search, profiles_to_fetch
        )
    except Exception:
        db.session.rollback()
        current_app.logger.exception("Could not start the candidate search.")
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
                **_results(search),
            }
        ),
        status_code,
    )


def _results(search, include_hidden=False, include_rejected=False):
    return {
        "candidates": search_results(search, include_hidden, include_rejected),
        "hidden_count": hidden_count(search),
        "rejected_count": rejected_count(search, include_hidden),
        "min_role_fit": min_role_fit(),
    }


@api.get("/search/<search_id>/candidates")
def get_search_candidates(search_id):
    search = db.session.get(Search, search_id)
    if search is None:
        return _error("Search not found.", 404)
    return jsonify(
        {
            "search_id": search.id,
            "criteria": search_criteria(search),
            "run": serialize_run(latest_run(search.id)),
            **_results(
                search,
                request.args.get("include_hidden") == "1",
                request.args.get("include_rejected") == "1",
            ),
        }
    )


@api.get("/searches")
def list_searches():
    searches = (
        Search.query.order_by(
            func.coalesce(Search.last_run_at, Search.created_at).desc()
        )
        .all()
    )
    counts = dict(
        RoleScore.query.with_entities(RoleScore.role_query, func.count())
        .filter(RoleScore.ai_score >= min_role_fit())
        .group_by(RoleScore.role_query)
        .all()
    )
    return jsonify(
        {
            "searches": [
                {
                    "search_id": search.id,
                    "criteria": search_criteria(search),
                    "created_at": search.created_at.isoformat(),
                    "last_run_at": (
                        search.last_run_at.isoformat() if search.last_run_at else None
                    ),
                    "candidate_count": counts.get(
                        normalize_role_query(search.technical_role), 0
                    ),
                    "run": serialize_run(latest_run(search.id)),
                }
                for search in searches
            ]
        }
    )


@api.delete("/searches/<search_id>")
def delete_search(search_id):
    search = db.session.get(Search, search_id)
    if search is None:
        return _error("Search not found.", 404)
    if active_run(search_id) is not None:
        return _error("Wait for this search to finish before deleting it.", 409)
    try:
        role_query = normalize_role_query(search.technical_role)
        # Explicitly remove runs so this also works with SQLite databases
        # that do not enforce ON DELETE CASCADE.
        SearchRun.query.filter_by(search_id=search_id).delete(synchronize_session=False)
        db.session.delete(search)
        db.session.flush()
        # Scores are shared across locations for the same role. Remove them
        # only when no saved search for that role still needs them.
        has_same_role = any(
            normalize_role_query(saved.technical_role) == role_query
            for saved in Search.query.all()
        )
        if not has_same_role:
            RoleScore.query.filter_by(role_query=role_query).delete(synchronize_session=False)
            RoleScreening.query.filter_by(role_query=role_query).delete(
                synchronize_session=False
            )
        db.session.commit()
    except Exception:
        db.session.rollback()
        current_app.logger.exception("Could not delete the saved search.")
        return _error("Could not delete the saved search.", 500)
    return jsonify({"deleted": True, "search_id": search_id})


@api.get("/scraper/status")
def get_scraper_status():
    return jsonify(scraper_status())


def _search_for_role(role_query):
    """The most recently run saved search for a role, if any."""
    matches = [
        search
        for search in Search.query.order_by(
            func.coalesce(Search.last_run_at, Search.created_at).desc()
        ).all()
        if normalize_role_query(search.technical_role) == role_query
    ]
    return matches[0] if matches else None


def _scored_roles(candidate, scores):
    """Every role the person is scored for, with the overall match for that
    role's latest saved search (None when the role has no saved search)."""
    person = serialize_candidate(candidate)
    roles = []
    for score in scores:
        search = _search_for_role(score.role_query)
        criteria = search_criteria(search) if search is not None else None
        overall = (
            score_candidate(person, criteria, {"role_match": score.ai_score})
            if criteria is not None
            else None
        )
        roles.append(
            {
                "role_query": score.role_query,
                "ai_score": score.ai_score,
                "final_score": overall["final_score"] if overall else None,
                "recommendation": overall["recommendation"] if overall else None,
                "search_id": search.id if search is not None else None,
                "search_criteria": criteria,
                "assessed_at": score.assessed_at.isoformat(),
            }
        )
    return roles


def _search_id_for_role(role_query):
    search = _search_for_role(role_query)
    return search.id if search else None


# --- Candidate Bank: every stored candidate, tags and reject ----------------


@api.get("/candidates")
def list_candidates():
    try:
        return jsonify(bank_listing(request.args))
    except BankRequestError as error:
        return _error(str(error), 400)


@api.post("/candidates/reject")
def reject():
    try:
        ids = reject_candidates(request.get_json(silent=True))
    except BankRequestError as error:
        return _error(str(error), 400)
    return jsonify({"rejected": ids})


@api.post("/candidates/restore")
def restore():
    try:
        ids = restore_candidates(request.get_json(silent=True))
    except BankRequestError as error:
        return _error(str(error), 400)
    return jsonify({"restored": ids})


@api.get("/tags")
def get_tags():
    return jsonify({"tags": list_tags()})


@api.post("/tags")
def post_tag():
    try:
        tag, created = create_tag(request.get_json(silent=True))
    except BankRequestError as error:
        return _error(str(error), 400)
    return jsonify({"tag": tag}), 201 if created else 200


@api.delete("/tags/<tag_id>")
def remove_tag(tag_id):
    if not delete_tag(tag_id):
        return _error("Tag not found.", 404)
    return jsonify({"deleted": True, "tag_id": tag_id})


# --- Role Master -----------------------------------------------------------------
# Anyone using the app can edit roles for now. When logins arrive, an admin
# check belongs on the write routes below (create, update, archive, restore).


@api.get("/roles")
def get_roles():
    return jsonify(list_roles(request.args.get("include_archived") == "1"))


@api.post("/roles")
def post_role():
    try:
        return jsonify(create_role(request.get_json(silent=True))), 201
    except RoleError as error:
        db.session.rollback()
        return _error(str(error), 400)


@api.patch("/roles/<role_id>")
def patch_role(role_id):
    try:
        return jsonify(update_role(role_id, request.get_json(silent=True)))
    except RoleNotFound as error:
        return _error(str(error), 404)
    except RoleError as error:
        db.session.rollback()
        return _error(str(error), 400)


@api.post("/roles/<role_id>/archive")
def archive_role(role_id):
    return _role_archive(role_id, True)


@api.post("/roles/<role_id>/restore")
def restore_role(role_id):
    return _role_archive(role_id, False)


def _role_archive(role_id, archived):
    try:
        return jsonify(set_archived(role_id, archived))
    except RoleNotFound as error:
        return _error(str(error), 404)


@api.post("/roles/suggest")
def suggest_role_titles():
    payload = request.get_json(silent=True)
    name = payload.get("name") if isinstance(payload, dict) else None
    if not isinstance(name, str) or not name.strip():
        return _error("Enter a role first.", 400)
    if len(name.strip()) > 100:
        return _error("Role names must be at most 100 characters.", 400)
    try:
        return jsonify({"name": " ".join(name.split()), "titles": suggest_titles(name)})
    except GeminiServiceError as error:
        return _error(str(error), 502)


@api.post("/tags/<tag_id>/candidates")
def add_tag_to_candidates(tag_id):
    return _tag_change(tag_id, add=True)


@api.delete("/tags/<tag_id>/candidates")
def remove_tag_from_candidates(tag_id):
    return _tag_change(tag_id, add=False)


def _tag_change(tag_id, add):
    try:
        count = tag_candidates(tag_id, request.get_json(silent=True), add=add)
    except BankRequestError as error:
        return _error(str(error), 400)
    if count is None:
        return _error("Tag not found.", 404)
    return jsonify({"tag_id": tag_id, "candidates": count})


@api.get("/candidates/<candidate_id>")
def get_candidate(candidate_id):
    candidate = db.session.get(Candidate, candidate_id)
    if candidate is None:
        return _error("Candidate not found.", 404)

    # Highest role fit first (the number the Candidates list shows), newest
    # first among equals.
    scores = sorted(
        candidate.role_scores,
        key=lambda score: (score.ai_score, score.assessed_at),
        reverse=True,
    )
    # Which role to show: the search the recruiter came from, a role they
    # picked on the profile, or else the best role fit.
    search = None
    shown = None
    search_id = request.args.get("search_id")
    role = request.args.get("role")
    if search_id:
        search = db.session.get(Search, search_id)
        if search is not None:
            role_query = normalize_role_query(search.technical_role)
            shown = next((s for s in scores if s.role_query == role_query), None)
    elif role:
        role_query = normalize_role_query(role)
        shown = next((s for s in scores if s.role_query == role_query), None)
        if shown is None:
            return _error("This candidate has no assessment for that role.", 404)
        search = _search_for_role(role_query)
    if shown is None and scores:
        shown = scores[0]
        search = _search_for_role(shown.role_query)

    details = serialize_candidate(candidate)
    if shown is not None and search is not None:
        details.update(serialize_score(candidate, shown, search_criteria(search)))
        details["search_id"] = search.id
        details["search_criteria"] = search_criteria(search)
    else:
        details.update(
            {
                "final_score": None,
                "recommendation": None,
                "role_match": shown.ai_score if shown else None,
                "experience_match": None,
                "location_match": None,
                "role_query": shown.role_query if shown else None,
                "summary": shown.ai_summary if shown else "",
                "ai_score": shown.ai_score if shown else None,
                "ai_summary": shown.ai_summary if shown else "",
                "timeline_json": (shown.timeline_json or []) if shown else [],
                "strengths": (shown.strengths or []) if shown else [],
                "concerns": (shown.concerns or []) if shown else [],
                "selection_reason": (shown.selection_reason or "") if shown else "",
                "assessed_at": shown.assessed_at.isoformat() if shown else None,
                "search_id": None,
                "search_criteria": None,
            }
        )
    details["scored_roles"] = _scored_roles(candidate, scores)
    details["other_roles"] = [
        {
            "role_query": score.role_query,
            "ai_score": score.ai_score,
            "ai_summary": score.ai_summary,
            "assessed_at": score.assessed_at.isoformat(),
            "search_id": _search_id_for_role(score.role_query),
        }
        for score in scores
        if shown is None or score.role_query != shown.role_query
    ]

    return jsonify({"candidate": details})


@api.delete("/internal/candidates/<candidate_id>")
def delete_candidate(candidate_id):
    authorization_error = _authorize_internal_request()
    if authorization_error:
        return authorization_error

    candidate = db.session.get(Candidate, candidate_id)
    if candidate is None:
        return _error("Candidate not found.", 404)

    try:
        remove_candidate_artifacts(candidate.linkedin_url)
    except (OSError, ValueError):
        current_app.logger.exception("Could not remove generated candidate artifacts.")
        return _error("Could not remove candidate data from generated files.", 500)

    blocked_urls = [candidate.linkedin_url]
    if candidate.linkedin_member_id:
        # API searches name people by member id, so block that form too.
        blocked_urls.append(member_id_url(candidate.linkedin_member_id))
    for blocked_url in blocked_urls:
        url_hash = profile_url_hash(blocked_url)
        if db.session.get(BlockedProfile, url_hash) is None:
            db.session.add(BlockedProfile(url_hash=url_hash))
    # Old per-search scores kept by migration 003, on databases that have it.
    if inspect(db.engine).has_table("search_candidates_archive"):
        db.session.execute(
            text("DELETE FROM search_candidates_archive WHERE candidate_id = :id"),
            {"id": candidate.id},
        )
    db.session.delete(candidate)
    db.session.commit()
    return jsonify({"deleted": True, "candidate_id": candidate_id})

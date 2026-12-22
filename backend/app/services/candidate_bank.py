"""Candidate Bank: every stored candidate in one filterable list.

Works on the database only (no source or Gemini calls). Filters run in Python
over all candidates, which is fine for the thousands a recruiting team stores,
and keeps the job-history rules (current job, job hopping) in one place.
Rejecting hides a person everywhere without deleting them; tags group people
under a recruiter's label such as "December 2026".
"""

import re
from datetime import datetime, timezone

from sqlalchemy.orm import selectinload

from ..extensions import db
from ..models import Candidate, CandidateTag, RoleScore, Search, Tag
from .search import _location_matches, normalize_role_query, serialize_candidate

PAGE_SIZE = 50
MAX_IDS = 500
TAG_NAME_MAX = 60
REASON_MAX = 300

# A job hopper has at least this many finished jobs (consecutive roles at one
# company are one job) lasting under this many months on average.
JOB_HOPPER_MIN_STINTS = 3
JOB_HOPPER_MAX_AVG_MONTHS = 18
SHORT_TERM_ROLE = re.compile(r"\b(intern|internship|trainee|apprentice)\b", re.IGNORECASE)

LOCATIONS = ("mangaluru", "udupi", "elsewhere")
SORTS = ("fit", "experience", "recent", "name", "rejected")
# show_rejected: "1" lists rejected people with everyone else, "only" lists just them.
REJECTED_MODES = {"1": "include", "only": "only"}


class BankRequestError(ValueError):
    """A filter or request body the Candidate Bank cannot use."""


# --- Derived fields ---------------------------------------------------------


def _month_index(value):
    if not value:
        return None
    year, month = value.split("-")
    return int(year) * 12 + int(month) - 1


def currently_employed(history):
    """True with an open-ended job, False without one, None with no history."""
    dated = [entry for entry in history or [] if entry.get("start_date")]
    if not dated:
        return None
    return any(not entry.get("end_date") for entry in dated)


def _stints(history):
    """Consecutive entries at the same company merged into one job."""
    stints = []
    for entry in history or []:
        key = (entry.get("company") or "").strip().casefold()
        start = _month_index(entry.get("start_date"))
        end = _month_index(entry.get("end_date"))
        role = entry.get("role") or ""
        last = stints[-1] if stints else None
        if last is not None and key and last["key"] == key:
            if start is not None:
                last["start"] = start if last["start"] is None else min(last["start"], start)
            last["open"] = last["open"] or (start is not None and end is None)
            if end is not None:
                last["end"] = end if last["end"] is None else max(last["end"], end)
            last["roles"].append(role)
        else:
            stints.append(
                {
                    "key": key,
                    "start": start,
                    "end": end,
                    "open": start is not None and end is None,
                    "roles": [role],
                }
            )
    return stints


def job_tenure(history):
    """(average months of finished jobs or None, job hopper flag).

    Promotions at one company are one job, and internships or traineeships
    are left out: short by design, they say nothing about loyalty.
    """
    lengths = [
        stint["end"] - stint["start"] + 1
        for stint in _stints(history)
        if not stint["open"]
        and stint["start"] is not None
        and stint["end"] is not None
        and stint["end"] >= stint["start"]
        and not all(SHORT_TERM_ROLE.search(role) for role in stint["roles"])
    ]
    if not lengths:
        return None, False
    average = sum(lengths) / len(lengths)
    hopper = len(lengths) >= JOB_HOPPER_MIN_STINTS and average < JOB_HOPPER_MAX_AVG_MONTHS
    return round(average), hopper


def location_group(location):
    if _location_matches(location, "Mangaluru"):
        return "mangaluru"
    if _location_matches(location, "Udupi"):
        return "udupi"
    return "elsewhere"


# --- Request parsing --------------------------------------------------------


def _text(args, key):
    return " ".join((args.get(key) or "").split()).casefold()


def _number(args, key, low=0, high=None):
    raw = (args.get(key) or "").strip()
    if not raw:
        return None
    try:
        value = float(raw)
    except ValueError as error:
        raise BankRequestError(f"{key} must be a number.") from error
    if value < low or (high is not None and value > high):
        raise BankRequestError(f"{key} is out of range.")
    return value


def _rejected_mode(args):
    value = (args.get("show_rejected") or "").strip().lower()
    if value and value not in REJECTED_MODES:
        raise BankRequestError("show_rejected must be 1 or only.")
    return REJECTED_MODES.get(value, "hide")


def _choice(args, key, allowed):
    value = (args.get(key) or "").strip().lower()
    if value and value not in allowed:
        raise BankRequestError(f"{key} must be one of: {', '.join(allowed)}.")
    return value or None


def parse_filters(args):
    locations = {
        item.strip().lower()
        for item in (args.get("location") or "").split(",")
        if item.strip()
    }
    if locations - set(LOCATIONS):
        raise BankRequestError("location must be mangaluru, udupi or elsewhere.")
    page = _number(args, "page", low=1) or 1
    return {
        "q": _text(args, "q"),
        "min_years": _number(args, "min_years", high=60),
        "max_years": _number(args, "max_years", high=60),
        "locations": locations,
        "company": _text(args, "company"),
        "current_company_only": args.get("current_company_only") == "1",
        "title": _text(args, "title"),
        "role": normalize_role_query(args.get("role") or "") or None,
        "min_fit": _number(args, "min_fit", high=100),
        "job_hopper": _choice(args, "job_hopper", ("hide", "only")),
        "employment": _choice(args, "employment", ("employed", "not_employed")),
        "tags": {item for item in (args.get("tags") or "").split(",") if item},
        "rejected_mode": _rejected_mode(args),
        "sort": _choice(args, "sort", SORTS) or "fit",
        "page": int(page),
    }


# --- Listing ----------------------------------------------------------------


def _search_ids_by_role():
    """The most recently run saved search for each role."""
    latest = {}
    for search in Search.query.all():
        key = normalize_role_query(search.technical_role)
        when = search.last_run_at or search.created_at
        if key not in latest or when > latest[key][0]:
            latest[key] = (when, search.id)
    return {key: search_id for key, (_, search_id) in latest.items()}


def _row(candidate, scores):
    history = candidate.employment_history or []
    average, hopper = job_tenure(history)
    return {
        "candidate": candidate,
        "scores": scores,
        "best_fit": max((score.ai_score for score in scores), default=None),
        "employed": currently_employed(history),
        "avg_tenure_months": average,
        "job_hopper": hopper,
        "location_group": location_group(candidate.work_location),
        "tag_ids": {link.tag_id for link in candidate.tag_links},
    }


def _haystack(candidate, *parts):
    return " ".join(part for part in parts if part).casefold()


def _matches(row, filters):
    candidate = row["candidate"]
    history = candidate.employment_history or []
    if filters["q"]:
        text = _haystack(
            candidate, candidate.name, candidate.headline, candidate.current_role,
            candidate.current_company, candidate.about, " ".join(candidate.skills or []),
        )
        if not all(word in text for word in filters["q"].split()):
            return False
    years = candidate.total_experience_years
    if filters["min_years"] is not None and (years is None or years < filters["min_years"]):
        return False
    if filters["max_years"] is not None and (years is None or years > filters["max_years"]):
        return False
    if filters["locations"] and row["location_group"] not in filters["locations"]:
        return False
    if filters["company"]:
        companies = [candidate.current_company]
        if not filters["current_company_only"]:
            companies += [entry.get("company") for entry in history]
        if filters["company"] not in _haystack(candidate, *companies):
            return False
    if filters["title"]:
        titles = [candidate.current_role, candidate.headline]
        titles += [entry.get("role") for entry in history]
        if filters["title"] not in _haystack(candidate, *titles):
            return False
    fit = row["fit"]
    if filters["role"] and fit is None:
        return False
    if filters["min_fit"] is not None and (fit is None or fit < filters["min_fit"]):
        return False
    if filters["job_hopper"] == "hide" and row["job_hopper"]:
        return False
    if filters["job_hopper"] == "only" and not row["job_hopper"]:
        return False
    if filters["employment"] == "employed" and row["employed"] is not True:
        return False
    if filters["employment"] == "not_employed" and row["employed"] is not False:
        return False
    if filters["tags"] and not row["tag_ids"] & filters["tags"]:
        return False
    return True


def _sort_key(sort):
    def none_last(value):
        return (value is None, -(value or 0))

    if sort == "experience":
        return lambda row: (none_last(row["candidate"].total_experience_years),
                            row["candidate"].name.casefold())
    if sort == "recent":
        return lambda row: (-row["candidate"].created_at.timestamp(),
                            row["candidate"].name.casefold())
    if sort == "name":
        return lambda row: row["candidate"].name.casefold()
    if sort == "rejected":
        # Most recently rejected first; people not rejected after them.
        return lambda row: (row["candidate"].rejected_at is None,
                            -(row["candidate"].rejected_at.timestamp()
                              if row["candidate"].rejected_at else 0),
                            row["candidate"].name.casefold())
    return lambda row: (none_last(row["fit"]), row["candidate"].name.casefold())


def bank_listing(args):
    filters = parse_filters(args)
    candidates = Candidate.query.options(
        selectinload(Candidate.tag_links).selectinload(CandidateTag.tag)
    ).all()
    scores_by_url = {}
    for score in RoleScore.query.all():
        scores_by_url.setdefault(score.linkedin_url, []).append(score)
    search_ids = _search_ids_by_role()

    rows = []
    for candidate in candidates:
        row = _row(candidate, scores_by_url.get(candidate.linkedin_url, []))
        if filters["role"]:
            row["fit"] = next(
                (s.ai_score for s in row["scores"] if s.role_query == filters["role"]), None
            )
        else:
            row["fit"] = row["best_fit"]
        rows.append(row)

    matching = [row for row in rows if _matches(row, filters)]
    rejected = sum(1 for row in matching if row["candidate"].rejected_at is not None)
    if filters["rejected_mode"] == "hide":
        matching = [row for row in matching if row["candidate"].rejected_at is None]
    elif filters["rejected_mode"] == "only":
        matching = [row for row in matching if row["candidate"].rejected_at is not None]
    matching.sort(key=_sort_key(filters["sort"]))

    page = filters["page"]
    shown = matching[(page - 1) * PAGE_SIZE: page * PAGE_SIZE]

    role_counts = {}
    for score in (s for row in rows for s in row["scores"]):
        role_counts[score.role_query] = role_counts.get(score.role_query, 0) + 1
    return {
        "candidates": [_serialize_row(row, search_ids) for row in shown],
        "total": len(matching),
        "pool_size": sum(1 for row in rows if row["candidate"].rejected_at is None),
        "page": page,
        "page_size": PAGE_SIZE,
        "facets": {
            "roles": [
                {"role_query": role, "count": count, "search_id": search_ids.get(role)}
                for role, count in sorted(role_counts.items())
            ],
            "tags": list_tags(),
            "rejected_count": rejected,
        },
    }


def _serialize_row(row, search_ids):
    details = serialize_candidate(row["candidate"])
    details.update(
        {
            "best_fit": row["best_fit"],
            "fit": row["fit"],
            "scores": sorted(
                (
                    {
                        "role_query": score.role_query,
                        "ai_score": score.ai_score,
                        "search_id": search_ids.get(score.role_query),
                    }
                    for score in row["scores"]
                ),
                key=lambda score: -score["ai_score"],
            ),
            "created_at": row["candidate"].created_at.isoformat(),
            "currently_employed": row["employed"],
            "job_hopper": row["job_hopper"],
            "avg_tenure_months": row["avg_tenure_months"],
        }
    )
    return details


# --- Reject and restore -----------------------------------------------------


def _candidates_from(body):
    ids = (body or {}).get("candidate_ids")
    if (
        not isinstance(ids, list)
        or not ids
        or len(ids) > MAX_IDS
        or not all(isinstance(item, str) for item in ids)
    ):
        raise BankRequestError(f"candidate_ids must list 1 to {MAX_IDS} candidate ids.")
    found = Candidate.query.filter(Candidate.id.in_(set(ids))).all()
    if not found:
        raise BankRequestError("None of those candidates exist.")
    return found


def reject_candidates(body):
    reason = (body or {}).get("reason")
    if reason is not None and not isinstance(reason, str):
        raise BankRequestError("reason must be text.")
    reason = " ".join((reason or "").split())[:REASON_MAX] or None
    candidates = _candidates_from(body)
    now = datetime.now(timezone.utc)
    for candidate in candidates:
        candidate.rejected_at = now
        candidate.rejection_reason = reason
    db.session.commit()
    return [candidate.id for candidate in candidates]


def restore_candidates(body):
    candidates = _candidates_from(body)
    for candidate in candidates:
        candidate.rejected_at = None
        candidate.rejection_reason = None
    db.session.commit()
    return [candidate.id for candidate in candidates]


# --- Tags -------------------------------------------------------------------


def list_tags():
    counts = dict(
        db.session.query(CandidateTag.tag_id, db.func.count())
        .group_by(CandidateTag.tag_id)
        .all()
    )
    tags = Tag.query.all()
    tags.sort(key=lambda tag: tag.created_at, reverse=True)
    return [
        {"id": tag.id, "name": tag.name, "count": counts.get(tag.id, 0)}
        for tag in tags
    ]


def create_tag(body):
    name = (body or {}).get("name")
    if not isinstance(name, str):
        raise BankRequestError("Give the tag a name.")
    name = " ".join(name.split())
    if not name or len(name) > TAG_NAME_MAX:
        raise BankRequestError(f"Tag names are 1 to {TAG_NAME_MAX} characters.")
    key = name.casefold()
    tag = Tag.query.filter_by(name_key=key).one_or_none()
    created = tag is None
    if created:
        tag = Tag(name=name, name_key=key)
        db.session.add(tag)
        db.session.commit()
    return {"id": tag.id, "name": tag.name}, created


def delete_tag(tag_id):
    tag = db.session.get(Tag, tag_id)
    if tag is None:
        return False
    # Explicit, for SQLite databases that do not enforce ON DELETE CASCADE.
    CandidateTag.query.filter_by(tag_id=tag_id).delete(synchronize_session=False)
    db.session.delete(tag)
    db.session.commit()
    return True


def tag_candidates(tag_id, body, add=True):
    tag = db.session.get(Tag, tag_id)
    if tag is None:
        return None
    candidates = _candidates_from(body)
    urls = [candidate.linkedin_url for candidate in candidates]
    existing = {
        link.linkedin_url
        for link in CandidateTag.query.filter(
            CandidateTag.tag_id == tag_id, CandidateTag.linkedin_url.in_(urls)
        )
    }
    if add:
        for url in urls:
            if url not in existing:
                db.session.add(CandidateTag(linkedin_url=url, tag_id=tag_id))
    else:
        CandidateTag.query.filter(
            CandidateTag.tag_id == tag_id, CandidateTag.linkedin_url.in_(urls)
        ).delete(synchronize_session=False)
    db.session.commit()
    return len(urls)

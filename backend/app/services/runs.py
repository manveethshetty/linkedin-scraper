"""Background execution of saved searches.

Searches take minutes (paid API runs, then one Gemini assessment per
person), so HTTP requests only queue a SearchRun and return. One worker
thread runs the queue in order, so this process never starts two paid API
runs at once.
"""

import logging
import queue
import threading
from datetime import datetime, timezone

from ..extensions import db
from ..models import SearchRun
from .candidate_source import CandidateSourceError, candidate_source_name
from .gemini import GeminiServiceError
from .search import CandidateDataError, execute_saved_search

logger = logging.getLogger(__name__)

_queue = queue.Queue()
_worker = None
_worker_lock = threading.Lock()

# Live progress per run, kept in memory: one worker in this process updates
# it and the polling requests read it. Lost on restart, which only costs the
# percentage display (runs left running are failed at startup anyway).
_progress = {}
_progress_lock = threading.Lock()

# Share of the progress bar each stage fills, in run order.
STAGES = (
    ("search", 0, 20),   # reading search result pages
    ("fetch", 20, 45),   # fetching full profiles of new people
    ("assess", 45, 99),  # Gemini assessing each candidate for the role
)

def _now():
    return datetime.now(timezone.utc)


def _stage_fraction(entry):
    done, total = entry.get("done"), entry.get("total")
    if isinstance(total, int) and total > 0 and isinstance(done, int):
        return max(0.0, min(1.0, done / total))
    if entry["stage"] == "search" and isinstance(done, int):
        # Pages read so far; the number of pages is not known in advance.
        return 1 - 0.5 ** max(done, 0)
    return 0.4  # waiting on a batch whose size or end is unknown


def run_progress(run):
    """{"stage", "done", "total", "percent", "stats"} for the results page."""
    if run is None:
        return None
    with _progress_lock:
        entry = dict(_progress.get(run.id) or {})
        entry["stats"] = dict(entry.get("stats") or {})
    stats = entry["stats"]
    if run.status == "completed":
        return {"stage": "done", "done": None, "total": None, "percent": 100, "stats": stats}
    if run.status == "queued":
        return {"stage": "queued", "done": None, "total": None, "percent": 0, "stats": stats}
    if run.status != "running":
        return {"stage": entry.get("stage"), "done": entry.get("done"),
                "total": entry.get("total"), "percent": None, "stats": stats}
    stage = entry.get("stage")
    bounds = {name: (start, end) for name, start, end in STAGES}
    if stage not in bounds:
        return {"stage": "search", "done": None, "total": None, "percent": 2, "stats": stats}
    start, end = bounds[stage]
    percent = round(start + (end - start) * _stage_fraction(entry))
    return {"stage": stage, "done": entry.get("done"), "total": entry.get("total"),
            "percent": percent, "stats": stats}


def serialize_run(run):
    if run is None:
        return None
    return {
        "run_id": run.id,
        "status": run.status,
        "message": run.message,
        "candidate_count": run.candidate_count,
        "created_at": run.created_at.isoformat() if run.created_at else None,
        "started_at": run.started_at.isoformat() if run.started_at else None,
        "finished_at": run.finished_at.isoformat() if run.finished_at else None,
        "profiles_to_fetch": run.profiles_to_fetch,
        # Kept for API compatibility; only the removed Playwright scraper
        # ever waited for a CAPTCHA.
        "waiting_for": None,
        "captcha_wait_minutes": None,
        "progress": run_progress(run),
    }


def latest_run(search_id):
    return (
        SearchRun.query.filter_by(search_id=search_id)
        .order_by(SearchRun.created_at.desc())
        .first()
    )


def active_run(search_id):
    return (
        SearchRun.query.filter(
            SearchRun.search_id == search_id,
            SearchRun.status.in_(SearchRun.ACTIVE_STATUSES),
        )
        .order_by(SearchRun.created_at.desc())
        .first()
    )


def enqueue_search_run(app, search, profiles_to_fetch):
    """Queue a run for the search, or return the one already queued or running.

    profiles_to_fetch is how many new profiles the run may fetch, as the
    person starting it asked.
    """
    existing = active_run(search.id)
    if existing is not None:
        return existing, False

    run = SearchRun(
        search_id=search.id, status="queued", profiles_to_fetch=profiles_to_fetch
    )
    db.session.add(run)
    db.session.commit()

    if app.config.get("SEARCH_RUNS_INLINE"):
        # Tests run the job in the request so results can be asserted directly.
        process_run(app, run.id)
        db.session.refresh(run)
    else:
        _ensure_worker(app)
        _queue.put(run.id)
    return run, True


def fail_interrupted_runs():
    """Runs left queued or running by a previous process will never finish."""
    interrupted = SearchRun.query.filter(
        SearchRun.status.in_(SearchRun.ACTIVE_STATUSES)
    ).all()
    for run in interrupted:
        run.status = "failed"
        run.message = "Interrupted because the backend restarted. Start the search again."
        run.finished_at = _now()
    if interrupted:
        db.session.commit()


def _ensure_worker(app):
    global _worker
    with _worker_lock:
        if _worker is None or not _worker.is_alive():
            _worker = threading.Thread(
                target=_worker_loop, args=(app,), name="search-run-worker", daemon=True
            )
            _worker.start()


def _worker_loop(app):
    while True:
        run_id = _queue.get()
        try:
            process_run(app, run_id)
        except Exception:
            logger.exception("Search run %s crashed.", run_id)
        finally:
            _queue.task_done()


def report_progress(run_id, message=None, stage=None, done=None, total=None, stats=None):
    """Record where a run is: stage ("search", "fetch", "assess"), counts, stats."""
    with _progress_lock:
        entry = _progress.setdefault(run_id, {"stats": {}})
        if stage is not None:
            entry.update(stage=stage, done=done, total=total)
        if stats:
            entry["stats"].update(stats)


def _set_message(run_id, message, **details):
    if details:
        report_progress(run_id, message, **details)
    run = db.session.get(SearchRun, run_id)
    if run is not None and run.status == "running" and message:
        run.message = message[:500]
        db.session.commit()


def _starting_message():
    try:
        name = candidate_source_name()
    except CandidateSourceError:
        return "Starting the candidate search"
    return {
        "apify": "Starting the candidate search (Apify)",
        "linkedin_master": "Starting the candidate search (LinkedIn Master API)",
    }.get(name, "Starting the candidate search")


def process_run(app, run_id):
    with app.app_context():
        run = db.session.get(SearchRun, run_id)
        if run is None or run.status != "queued":
            return
        run.status = "running"
        run.started_at = _now()
        run.message = _starting_message()
        with _progress_lock:
            _progress[run_id] = {"stage": "search", "done": 0, "total": None, "stats": {}}
        db.session.commit()

        status, message, candidate_count = "failed", None, None
        try:
            results = execute_saved_search(
                run.search,
                on_progress=lambda text=None, **details: _set_message(run_id, text, **details),
                profiles_to_fetch=run.profiles_to_fetch,
            )
            status = "completed"
            candidate_count = len(results)
            message = f"Finished with {candidate_count} candidates."
        except (CandidateSourceError, GeminiServiceError, CandidateDataError) as error:
            db.session.rollback()
            message = str(error)
        except Exception:
            db.session.rollback()
            logger.exception("Search run %s failed.", run_id)
            message = "Candidate search failed due to a server error."

        run = db.session.get(SearchRun, run_id)
        run.status = status
        run.message = message
        run.candidate_count = candidate_count
        run.finished_at = _now()
        db.session.commit()
        db.session.remove()

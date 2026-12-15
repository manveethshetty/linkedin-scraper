"""Background execution of saved searches.

A scrape is paced like a person browsing and can take well over 30 minutes,
so HTTP requests only queue a SearchRun and return. One worker thread runs
the queue in order, so this process never drives two browsers at once
(search.py also holds a machine-wide lock).
"""

import logging
import queue
import threading
from datetime import datetime, timezone

from ..extensions import db
from ..models import SearchRun
from .candidate_source import CandidateSourceError, VerificationRequiredError
from .gemini import GeminiServiceError
from .search import CandidateDataError, execute_saved_search

logger = logging.getLogger(__name__)

_queue = queue.Queue()
_worker = None
_worker_lock = threading.Lock()

# Copies of login.CAPTCHA_WAITING_MESSAGE and login.CAPTCHA_WAIT_MINUTES (the
# scraper is not importable from here); a test keeps them the same.
CAPTCHA_WAITING_MESSAGE = (
    "LinkedIn CAPTCHA: waiting for someone to solve it in the scraper's browser window."
)
CAPTCHA_WAIT_MINUTES = 5

SKIPPED_FOR_VERIFICATION = (
    "Skipped: LinkedIn verification is required before more searches can run."
)


def _now():
    return datetime.now(timezone.utc)


def _waiting_for(run):
    """"captcha" while the scraper waits for a person to solve one."""
    if run.status == "running" and (run.message or "").strip().startswith(
        CAPTCHA_WAITING_MESSAGE
    ):
        return "captcha"
    return None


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
        "waiting_for": _waiting_for(run),
        "captcha_wait_minutes": CAPTCHA_WAIT_MINUTES,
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


def verification_pending():
    """True while the most recent finished run stopped for LinkedIn verification."""
    last_finished = (
        SearchRun.query.filter(~SearchRun.status.in_(SearchRun.ACTIVE_STATUSES))
        .order_by(SearchRun.finished_at.desc(), SearchRun.created_at.desc())
        .first()
    )
    return last_finished is not None and last_finished.status == "verification_required"


def enqueue_search_run(app, search):
    """Queue a run for the search, or return the one already queued or running."""
    existing = active_run(search.id)
    if existing is not None:
        return existing, False

    run = SearchRun(search_id=search.id, status="queued")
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


def _set_message(run_id, message):
    run = db.session.get(SearchRun, run_id)
    if run is not None and run.status == "running":
        run.message = message[:500]
        db.session.commit()


def process_run(app, run_id):
    with app.app_context():
        run = db.session.get(SearchRun, run_id)
        if run is None or run.status != "queued":
            return
        run.status = "running"
        run.started_at = _now()
        run.message = "Starting the LinkedIn scraper"
        db.session.commit()

        status, message, candidate_count = "failed", None, None
        try:
            results = execute_saved_search(
                run.search, on_progress=lambda text: _set_message(run_id, text)
            )
            status = "completed"
            candidate_count = len(results)
            message = f"Finished with {candidate_count} candidates."
        except VerificationRequiredError as error:
            db.session.rollback()
            status, message = "verification_required", str(error)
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
        if status == "verification_required":
            # Stop everything still waiting: more LinkedIn activity on a
            # challenged account makes things worse.
            for waiting in SearchRun.query.filter_by(status="queued").all():
                waiting.status = "failed"
                waiting.message = SKIPPED_FOR_VERIFICATION
                waiting.finished_at = _now()
        db.session.commit()
        db.session.remove()

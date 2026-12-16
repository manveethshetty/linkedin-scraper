import json
import os
import subprocess
import sys
import threading
import time
from collections import deque
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[3]
SCRIPT_PATH = PROJECT_ROOT / "scraper" / "search.py"
# search.py exit codes (see EXIT_* in search.py).
EXIT_VERIFICATION_REQUIRED = 3
EXIT_BUSY = 4
# Runs are paced like a person browsing and routinely take 30+ minutes; this
# is only a safety net for a hung browser.
DEFAULT_TIMEOUT_MINUTES = 180


class LinkedInScraperError(Exception):
    pass


class LinkedInVerificationRequired(LinkedInScraperError):
    def __init__(self, message, reason=None):
        super().__init__(message)
        self.reason = reason


def _timeout_seconds():
    try:
        minutes = float(os.getenv("SCRAPER_TIMEOUT_MINUTES", DEFAULT_TIMEOUT_MINUTES))
    except ValueError:
        minutes = DEFAULT_TIMEOUT_MINUTES
    return max(minutes, 0.01) * 60


def _kill_process_tree(process):
    """Kill the scraper and the browser processes it started."""
    if process.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(process.pid)],
            capture_output=True,
            check=False,
        )
    else:
        import signal

        try:
            os.killpg(process.pid, signal.SIGKILL)
        except OSError:
            process.kill()
    process.wait()


def search_linkedin_candidates(
    criteria, known_profile_urls, blocked_profile_hashes=(), on_progress=None
):
    """Run search.py and return {"candidates": [...], "known_profile_urls": [...]}.

    The request goes over stdin so the known-URL list can grow without limit.
    on_progress, if given, is called from this thread with the scraper's
    latest log line whenever it changes.
    """
    if not SCRIPT_PATH.exists():
        raise LinkedInScraperError("LinkedIn Playwright scraper script was not found.")

    request = json.dumps(
        {
            "criteria": criteria,
            "known_profile_urls": list(known_profile_urls),
            "blocked_profile_hashes": list(blocked_profile_hashes),
        },
        ensure_ascii=False,
    )
    popen_options = {}
    if os.name != "nt":
        popen_options["start_new_session"] = True

    try:
        process = subprocess.Popen(
            [sys.executable, str(SCRIPT_PATH), "--stdin"],
            cwd=str(PROJECT_ROOT),
            # The scraper's pipes must be UTF-8 like the decoding below; on
            # Windows they default to cp1252, which garbles "·", accents and
            # non-Latin names, and fails outright on emoji.
            env={**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"},
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            **popen_options,
        )
    except OSError as error:
        raise LinkedInScraperError(
            f"Could not start the Playwright scraper ({type(error).__name__})."
        ) from error

    stdout_chunks = []
    stderr_tail = deque(maxlen=50)

    def read_stdout():
        stdout_chunks.append(process.stdout.read())

    def read_stderr():
        for line in process.stderr:
            line = line.strip()
            if line:
                stderr_tail.append(line)
                # Show the scraper's log in the backend's terminal as well.
                print(f"[scraper] {line}", file=sys.stderr, flush=True)

    readers = [
        threading.Thread(target=read_stdout, daemon=True),
        threading.Thread(target=read_stderr, daemon=True),
    ]
    for reader in readers:
        reader.start()

    try:
        process.stdin.write(request)
        process.stdin.close()
    except OSError:
        pass  # The scraper exited early; its exit code explains why.

    deadline = time.monotonic() + _timeout_seconds()
    last_reported = None
    try:
        while process.poll() is None:
            if time.monotonic() > deadline:
                _kill_process_tree(process)
                raise LinkedInScraperError(
                    "LinkedIn scraping exceeded the SCRAPER_TIMEOUT_MINUTES safety limit."
                )
            latest = stderr_tail[-1] if stderr_tail else None
            if on_progress and latest and latest != last_reported:
                on_progress(latest)
                last_reported = latest
            time.sleep(1)
    except BaseException:
        _kill_process_tree(process)
        raise
    finally:
        for reader in readers:
            reader.join(timeout=5)
        process.stdout.close()
        process.stderr.close()

    stdout = "".join(stdout_chunks).strip()
    try:
        payload = json.loads(stdout) if stdout else None
    except json.JSONDecodeError:
        payload = None

    if process.returncode == EXIT_VERIFICATION_REQUIRED:
        message = (payload or {}).get("message") or "LinkedIn requires manual verification."
        raise LinkedInVerificationRequired(message, (payload or {}).get("reason"))
    if process.returncode == EXIT_BUSY:
        raise LinkedInScraperError(
            (payload or {}).get("message") or "Another LinkedIn scrape is already running."
        )
    if process.returncode != 0:
        message = "\n".join(stderr_tail)
        raise LinkedInScraperError(
            message[-800:] if message else "LinkedIn Playwright scraping failed."
        )
    if not isinstance(payload, dict):
        raise LinkedInScraperError("LinkedIn Playwright scraper returned invalid JSON.")

    candidates = payload.get("candidates")
    if not isinstance(candidates, list):
        raise LinkedInScraperError(
            "LinkedIn Playwright scraper returned no candidate array."
        )
    known_profile_urls = payload.get("known_profile_urls", [])
    if not isinstance(known_profile_urls, list) or not all(
        isinstance(url, str) for url in known_profile_urls
    ):
        raise LinkedInScraperError(
            "LinkedIn Playwright scraper returned invalid known profile URLs."
        )
    return {
        "candidates": candidates,
        "known_profile_urls": known_profile_urls,
    }

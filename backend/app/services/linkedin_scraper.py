import json
import os
import subprocess
import sys
from pathlib import Path


class LinkedInScraperError(Exception):
    pass


def search_linkedin_candidates(criteria, known_profile_urls):
    project_root = Path(__file__).resolve().parents[3]
    script = project_root / "search.py"
    if not script.exists():
        raise LinkedInScraperError("LinkedIn Playwright scraper script was not found.")

    env = os.environ.copy()

    try:
        completed = subprocess.run(
            [
                sys.executable,
                str(script),
                json.dumps(criteria, ensure_ascii=False),
                json.dumps(known_profile_urls, ensure_ascii=False),
            ],
            cwd=str(project_root),
            env=env,
            capture_output=True,
            text=True,
            timeout=20 * 60,
            check=False,
        )
    except subprocess.TimeoutExpired as error:
        raise LinkedInScraperError(
            "LinkedIn scraping exceeded the manual verification timeout."
        ) from error
    except OSError as error:
        raise LinkedInScraperError(
            f"Could not start the Playwright scraper ({type(error).__name__})."
        ) from error

    if completed.returncode != 0:
        message = completed.stderr.strip() or completed.stdout.strip()
        raise LinkedInScraperError(
            message[-800:] if message else "LinkedIn Playwright scraping failed."
        )

    try:
        payload = json.loads(completed.stdout)
    except json.JSONDecodeError as error:
        raise LinkedInScraperError(
            "LinkedIn Playwright scraper returned invalid JSON."
        ) from error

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

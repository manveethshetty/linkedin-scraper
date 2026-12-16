"""Today's profile usage: the scraper's state file, or the API sources'.

Only the date and the number of profiles are read; the URLs in the
scraper's file are never returned.
"""

import json
import os
from datetime import date

from .privacy import OUTPUT_DIR

# Must equal search.DAILY_PROFILE_LIMIT in the root scraper (a test checks it).
DAILY_PROFILE_LIMIT = 50


def per_run_limit():
    """MAX_PROFILES_PER_RUN as the scraper reads it, capped at the daily limit."""
    raw = os.getenv("MAX_PROFILES_PER_RUN", "").strip()
    try:
        value = int(raw)
    except ValueError:
        return DAILY_PROFILE_LIMIT
    return max(1, min(value, DAILY_PROFILE_LIMIT))


def profiles_used_today():
    from .candidate_source import uses_linkedin_account

    if not uses_linkedin_account():
        # API sources count the full profiles they fetched (api_source.py).
        from .api_source import profiles_used_today as api_profiles_used_today

        return api_profiles_used_today()
    path = OUTPUT_DIR / "scrape-daily-limit.json"
    today = date.today().isoformat()
    try:
        with path.open(encoding="utf-8") as state_file:
            saved = json.load(state_file)
    except (OSError, ValueError):
        return 0
    if not isinstance(saved, dict) or saved.get("date") != today:
        return 0
    urls = saved.get("visited_urls")
    return len(urls) if isinstance(urls, list) else 0


def scraper_status(verification_pending):
    return {
        "date": date.today().isoformat(),
        "profiles_used_today": profiles_used_today(),
        "daily_limit": DAILY_PROFILE_LIMIT,
        "per_run_limit": per_run_limit(),
        "verification_pending": verification_pending,
    }

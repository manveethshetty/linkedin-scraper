"""Today's profile usage: how many full profiles the API sources fetched.

There is no daily cap: each search fetches the number of profiles the person
starting it asked for. The keys of the status response are kept for
compatibility; daily_limit is null and verification_pending is always false.
"""

from datetime import date

from .privacy import OUTPUT_DIR  # noqa: F401  (tests redirect it)


def profiles_used_today():
    from .api_source import profiles_used_today as api_profiles_used_today

    return api_profiles_used_today()


def scraper_status():
    return {
        "date": date.today().isoformat(),
        "profiles_used_today": profiles_used_today(),
        "daily_limit": None,
        "per_run_limit": None,
        "verification_pending": False,
    }

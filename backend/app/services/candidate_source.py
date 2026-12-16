import os

from .data_providers import ProviderError
from .linkedin_scraper import (
    LinkedInScraperError,
    LinkedInVerificationRequired,
    search_linkedin_candidates,
)

# CANDIDATE_SOURCE picks where people come from:
# - apify (default): Apify's harvestapi actors, no LinkedIn account.
# - linkedin_master: the LinkedIn Master API on RapidAPI, no LinkedIn account.
# - linkedin_scraper: the old Playwright scraper (search.py), which logs in
#   with our own LinkedIn account. Opt-in only: LinkedIn flagged that account.
# CANDIDATE_FALLBACK_SOURCE (apify or linkedin_master) is tried when the
# chosen API source fails or finds nobody.
API_SOURCES = ("apify", "linkedin_master")
SCRAPER_SOURCE = "linkedin_scraper"
DEFAULT_SOURCE = "apify"


class CandidateSourceError(Exception):
    pass


class VerificationRequiredError(CandidateSourceError):
    """The source stopped because a person must complete a LinkedIn check."""


def candidate_source_name():
    name = os.getenv("CANDIDATE_SOURCE", "").strip().lower() or DEFAULT_SOURCE
    if name not in (*API_SOURCES, SCRAPER_SOURCE):
        raise CandidateSourceError(
            f"CANDIDATE_SOURCE must be one of {', '.join((*API_SOURCES, SCRAPER_SOURCE))}."
        )
    return name


def uses_linkedin_account():
    """True only for the Playwright scraper; API sources never log in."""
    try:
        return candidate_source_name() == SCRAPER_SOURCE
    except CandidateSourceError:
        return False


def search_candidates(
    criteria, known_profile_urls=None, blocked_profile_hashes=None, on_progress=None
):
    name = candidate_source_name()
    if name in API_SOURCES:
        from .api_source import search_api_candidates

        try:
            return search_api_candidates(
                name,
                criteria,
                known_profile_urls or [],
                blocked_profile_hashes or [],
                on_progress=on_progress,
            )
        except ProviderError as error:
            raise CandidateSourceError(str(error)) from error

    try:
        return search_linkedin_candidates(
            criteria,
            known_profile_urls or [],
            blocked_profile_hashes or [],
            on_progress=on_progress,
        )
    except LinkedInVerificationRequired as error:
        raise VerificationRequiredError(str(error)) from error
    except LinkedInScraperError as error:
        raise CandidateSourceError(str(error)) from error

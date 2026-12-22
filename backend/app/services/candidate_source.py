import os

from .data_providers import ProviderError

# CANDIDATE_SOURCE picks where people come from; neither uses a LinkedIn account:
# - apify (default): Apify's harvestapi actors.
# - linkedin_master: the LinkedIn Master API on RapidAPI.
# CANDIDATE_FALLBACK_SOURCE (apify or linkedin_master) is tried when the
# chosen source fails or finds nobody. The old Playwright scraper was removed
# (it is in git history).
API_SOURCES = ("apify", "linkedin_master")
DEFAULT_SOURCE = "apify"


class CandidateSourceError(Exception):
    pass


def candidate_source_name():
    name = os.getenv("CANDIDATE_SOURCE", "").strip().lower() or DEFAULT_SOURCE
    if name not in API_SOURCES:
        raise CandidateSourceError(
            f"CANDIDATE_SOURCE must be one of {', '.join(API_SOURCES)}."
        )
    return name


def search_candidates(
    criteria,
    known_profile_urls=None,
    blocked_profile_hashes=None,
    on_progress=None,
    profiles_to_fetch=None,
):
    """New people for the criteria, fetching at most profiles_to_fetch profiles."""
    from .api_source import search_api_candidates

    name = candidate_source_name()
    try:
        return search_api_candidates(
            name,
            criteria,
            known_profile_urls or [],
            blocked_profile_hashes or [],
            on_progress=on_progress,
            profiles_to_fetch=profiles_to_fetch,
        )
    except ProviderError as error:
        raise CandidateSourceError(str(error)) from error

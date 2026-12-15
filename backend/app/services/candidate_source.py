from .linkedin_scraper import (
    LinkedInScraperError,
    LinkedInVerificationRequired,
    search_linkedin_candidates,
)


class CandidateSourceError(Exception):
    pass


class VerificationRequiredError(CandidateSourceError):
    """The source stopped because a person must complete a LinkedIn check."""


def search_candidates(
    criteria, known_profile_urls=None, blocked_profile_hashes=None, on_progress=None
):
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

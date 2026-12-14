from .linkedin_scraper import LinkedInScraperError, search_linkedin_candidates


class CandidateSourceError(Exception):
    pass


def search_candidates(criteria, known_profile_urls=None):
    try:
        return search_linkedin_candidates(criteria, known_profile_urls or [])
    except LinkedInScraperError as error:
        raise CandidateSourceError(str(error)) from error

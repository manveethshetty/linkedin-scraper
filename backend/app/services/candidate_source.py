from .linkedin_scraper import LinkedInScraperError, search_linkedin_candidates


class CandidateSourceError(Exception):
    pass


def search_candidates(criteria):
    try:
        return search_linkedin_candidates(criteria)
    except LinkedInScraperError as error:
        raise CandidateSourceError(str(error)) from error

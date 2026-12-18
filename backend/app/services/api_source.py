"""Candidate search through people-data APIs, without any LinkedIn account.

Replaces the Playwright scraper (search.py), whose LinkedIn account was
flagged. The main source is Apify's harvestapi actors; the LinkedIn Master
API on RapidAPI is the backup, used when Apify fails or finds nobody.

Apify runs in two phases so that, as AGENT.md requires, nobody already stored
or blocked has their profile fetched:

1. ``harvestapi/linkedin-profile-search`` in Short mode reads search pages
   ($0.10 per page of up to 25 people) and returns profile URLs only.
2. People already in the database are returned as ``known_profile_urls`` (so
   they are scored for this role), blocked people are dropped, and only new
   people go to ``harvestapi/linkedin-profile-scraper`` ($0.004 each).

State lives in output/, written atomically like the scraper's:
- api-daily-usage.json: full profiles fetched today, capped at
  DAILY_PROFILE_LIMIT and MAX_PROFILES_PER_RUN (scraper_status.py).
- api-search-progress.json: the next result page (Apify) or offset (backup)
  per source, role and city, so daily runs go deeper; resets at the end of
  the results. Also caches LinkedIn location ids. No personal data.
"""

import json
import os
import time
from datetime import date

from . import data_providers as dp

SOURCES = ("apify", "linkedin_master")
APIFY_BASE = "https://api.apify.com/v2"
SEARCH_ACTOR = "harvestapi~linkedin-profile-search"
PROFILE_ACTOR = "harvestapi~linkedin-profile-scraper"
PROFILE_MODE = "Profile details no email ($4 per 1k)"
APIFY_PAGE_SIZE = 25
LINKEDIN_MASTER_PAGE_SIZE = 50
MAX_RESULT_PAGES = 100  # LinkedIn shows at most 100 pages per search.
TERMINAL_STATUSES = {"SUCCEEDED", "FAILED", "ABORTED", "TIMED-OUT"}
USAGE_FILE = "api-daily-usage.json"
PROGRESS_FILE = "api-search-progress.json"


# --- settings ----------------------------------------------------------------


def _int_env(name, default, minimum, maximum):
    try:
        value = int(os.getenv(name, "").strip())
    except ValueError:
        return default
    return max(minimum, min(value, maximum))


def max_search_pages_per_run():
    """Search pages one run may read per city (each Apify page costs $0.10)."""
    return _int_env("MAX_SEARCH_PAGES_PER_RUN", 4, 1, MAX_RESULT_PAGES)


def apify_max_charge_usd():
    try:
        value = float(os.getenv("APIFY_MAX_CHARGE_USD", "").strip())
    except ValueError:
        return 1.0
    return max(0.1, value)


def run_timeout_seconds():
    """Safety net for one Apify run; SCRAPER_TIMEOUT_MINUTES keeps its meaning."""
    try:
        minutes = float(os.getenv("SCRAPER_TIMEOUT_MINUTES", "").strip())
    except ValueError:
        minutes = 30
    return max(minutes, 0.5) * 60


def fallback_source(primary):
    value = os.getenv("CANDIDATE_FALLBACK_SOURCE", "").strip().lower()
    if value in ("", "none", "off", primary) or value not in SOURCES:
        return None
    return value


# --- state files ---------------------------------------------------------------


def _output_dir():
    # Imported late: scraper_status imports privacy, which imports search,
    # which imports this module through candidate_source.
    from .scraper_status import OUTPUT_DIR

    return OUTPUT_DIR


def _read_state(name):
    try:
        with (_output_dir() / name).open(encoding="utf-8") as state_file:
            value = json.load(state_file)
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _write_state(name, value):
    path = _output_dir() / name
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    with temporary.open("w", encoding="utf-8") as state_file:
        json.dump(value, state_file, indent=2)
        state_file.flush()
    temporary.replace(path)


def profiles_used_today():
    saved = _read_state(USAGE_FILE)
    if saved.get("date") != date.today().isoformat():
        return 0
    count = saved.get("profiles")
    return count if isinstance(count, int) and count >= 0 else 0


def _record_usage(profiles):
    _write_state(
        USAGE_FILE,
        {"date": date.today().isoformat(), "profiles": profiles_used_today() + profiles},
    )


def profiles_allowed_now():
    from .scraper_status import DAILY_PROFILE_LIMIT, per_run_limit

    return max(0, min(per_run_limit(), DAILY_PROFILE_LIMIT - profiles_used_today()))


class Progress:
    """Where each (source, role, city) search continues next run."""

    def __init__(self):
        self.state = _read_state(PROGRESS_FILE)

    @staticmethod
    def key(source, role_query, city):
        return f"{source}|{role_query}|{city}"

    def get(self, key, default):
        value = self.state.get(key)
        return value if isinstance(value, int) and value >= 0 else default

    def set(self, key, value):
        """Kept in memory until commit(), so a failed run re-reads its pages."""
        self.state[key] = value

    def commit(self):
        _write_state(PROGRESS_FILE, self.state)


# --- shared search logic -------------------------------------------------------


class Gatherer:
    """Sorts search hits into new, already-stored and blocked people."""

    def __init__(self, known_profile_urls, blocked_profile_hashes):
        from .search import normalize_source_url

        self._normalize = normalize_source_url
        self.known = {self.normalize(url) for url in known_profile_urls}
        self.known.discard(None)
        self.blocked = set(blocked_profile_hashes)
        self.new = []  # (normalized url, hit)
        self.met_known = []
        self.blocked_count = 0

    def normalize(self, url):
        url = dp.linkedin_profile_url(url)
        if not url:
            return None
        try:
            return self._normalize(url)
        except Exception:  # CandidateDataError; any bad URL is just skipped.
            return None

    def is_blocked(self, normalized):
        from .search import profile_url_hash

        return profile_url_hash(normalized) in self.blocked

    def add(self, url, hit):
        """Returns True when the hit is a new person."""
        normalized = self.normalize(url)
        if not normalized:
            return False
        if self.is_blocked(normalized):
            self.blocked_count += 1
            return False
        if normalized in self.known:
            if normalized not in self.met_known:
                self.met_known.append(normalized)
            return False
        if any(normalized == seen for seen, _ in self.new):
            return False
        self.new.append((normalized, hit))
        return True


def _report(on_progress, message, **details):
    """Progress line plus, for the results page, stage/done/total/stats."""
    if on_progress:
        on_progress(message, **details) if details else on_progress(message)


# --- Apify -------------------------------------------------------------------


class ApifyClient:
    def __init__(self):
        self.token = dp.env_key("APIFY_API_TOKEN", "Apify")
        self.last_status_message = ""

    def headers(self):
        return {"Authorization": f"Bearer {self.token}", "Content-Type": "application/json"}

    def run(self, actor, actor_input, on_wait=None):
        """Start an actor, wait for it, and return its dataset items."""
        started = dp.request_json(
            "POST",
            f"{APIFY_BASE}/acts/{actor}/runs",
            headers=self.headers(),
            params={"waitForFinish": 60, "maxTotalChargeUsd": apify_max_charge_usd()},
            body=actor_input,
            provider="Apify",
        )
        run = started.get("data") or {}
        deadline = time.monotonic() + run_timeout_seconds()
        while run.get("status") not in TERMINAL_STATUSES:
            if time.monotonic() > deadline:
                try:
                    dp.request_json(
                        "POST", f"{APIFY_BASE}/actor-runs/{run.get('id')}/abort",
                        headers=self.headers(), provider="Apify",
                    )
                except dp.ProviderError:
                    pass  # The run is reported as timed out either way.
                raise dp.ProviderError(
                    "Apify: the run exceeded the SCRAPER_TIMEOUT_MINUTES safety limit."
                )
            if on_wait:
                on_wait()
            run = (
                dp.request_json(
                    "GET",
                    f"{APIFY_BASE}/actor-runs/{run.get('id')}",
                    headers=self.headers(),
                    params={"waitForFinish": 60},
                    provider="Apify",
                ).get("data")
                or {}
            )
        self.last_status_message = str(run.get("statusMessage") or "")
        if run.get("status") != "SUCCEEDED":
            raise dp.ProviderError(f"Apify: the {actor.split('~')[1]} run ended {run.get('status')}.")
        items = dp.request_json(
            "GET",
            f"{APIFY_BASE}/datasets/{run.get('defaultDatasetId')}/items",
            headers=self.headers(),
            params={"clean": "true", "format": "json"},
            provider="Apify",
        )
        if not isinstance(items, list):
            raise dp.ProviderError("Apify: the run's results were not a list.")
        return [item for item in items if isinstance(item, dict)]


def _search_apify(criteria, allowed, gatherer, progress, on_progress):
    client = ApifyClient()
    role = criteria["technical_role"]
    from .search import normalize_role_query

    role_query = normalize_role_query(role)
    cities = dp.search_cities(criteria["work_location"])
    share = dp.per_city_limit(allowed, cities)
    first_page_empty = True

    pages_read = 0
    for city in cities:
        key = Progress.key("apify", role_query, city)
        page = progress.get(key, 1) or 1
        found_here = 0
        for _ in range(max_search_pages_per_run()):
            _report(
                on_progress, f"Searching LinkedIn for {role} in {city} (result page {page})",
                stage="search", done=pages_read, stats={"source": "Apify"},
            )
            items = client.run(
                SEARCH_ACTOR,
                {
                    "currentJobTitles": [role],
                    "locations": [f"{city}, Karnataka, India"],
                    "profileScraperMode": "Short",
                    "startPage": page,
                    "takePages": 1,
                    "maxItems": APIFY_PAGE_SIZE,
                },
            )
            pages_read += 1
            if items:
                first_page_empty = False
            for item in items:
                if gatherer.add(item.get("linkedinUrl"), item):
                    found_here += 1
            _report(
                on_progress, f"Read result page {page} in {city}",
                stage="search", done=pages_read,
                stats={"people_seen": len(gatherer.new) + len(gatherer.met_known)
                       + gatherer.blocked_count,
                       "already_stored": len(gatherer.met_known)},
            )
            total_pages = dp.first(items[0], "_meta.pagination.totalPages") if items else None
            at_end = (
                not items
                or len(items) < APIFY_PAGE_SIZE
                or (isinstance(total_pages, int) and page >= total_pages)
                or page >= MAX_RESULT_PAGES
            )
            if found_here > share:
                # This page has more new people than this run may fetch:
                # read it again next time (stored people are skipped then).
                progress.set(key, page)
                break
            if at_end:
                progress.set(key, 1)
                break
            page += 1
            progress.set(key, page)
            if found_here >= share:
                break

    new = gatherer.new[:allowed]
    if not new:
        progress.commit()
        return [], first_page_empty

    # Search results name people by member id ("/in/ACwAA..."), which is
    # case-sensitive: send the URL exactly as the search gave it (the
    # normalized form is lower-cased and LinkedIn does not find it).
    requests_by_url = {}
    for normalized, hit in new:
        requests_by_url[normalized] = (dp.linkedin_profile_url(hit.get("linkedinUrl")), hit)
    fetching = f"Fetching {len(new)} new {'profile' if len(new) == 1 else 'profiles'}"
    _report(on_progress, fetching, stage="fetch", done=None, total=None,
            stats={"new_people": len(new)})
    profiles = client.run(
        PROFILE_ACTOR,
        {"urls": [url for url, _ in requests_by_url.values()], "profileScraperMode": PROFILE_MODE},
        on_wait=lambda: _report(on_progress, fetching),
    )
    records, errors, unusable = [], [], 0
    for item in profiles:
        # Each result names the URL it was asked for; its own linkedinUrl is
        # the public one, which differs from the member-id URL we sent.
        asked = gatherer.normalize(dp.first(item, "originalQuery.url", "originalQuery.query"))
        if asked not in requests_by_url:
            continue
        _, hit = requests_by_url.pop(asked)
        if item.get("error") or not item.get("linkedinUrl"):
            errors.append(str(item.get("error") or "no profile returned"))
            continue
        public = gatherer.normalize(item.get("linkedinUrl"))
        if not public or gatherer.is_blocked(public):
            gatherer.blocked_count += 1
            continue  # A blocked person is never returned or stored.
        record = dp.ApifyHarvest.record(item)
        record["linkedin_member_id"] = member_id_of(hit) or member_id_of(item)
        if not usable(record):
            unusable += 1
            continue
        records.append(record)
    _record_usage(len(records) + unusable)  # Apify charged for both.
    if unusable:
        _report(on_progress, f"Skipped {unusable} profiles with missing or invalid data")
    _report(on_progress, f"Fetched {len(records)} of {len(new)} profiles",
            stage="fetch", done=len(records), total=len(new),
            stats={"profiles_fetched": len(records)})
    if errors and not records:
        # Nothing was charged for these; re-read the page next run.
        raise dp.ProviderError(f"Apify: no profile could be fetched ({errors[0]}).")
    if not profiles:
        # A "succeeded" run with no results at all: Apify's free plan does
        # this when asked for more than 10 profiles in one run.
        raise dp.ProviderError(apify_empty_run_message(client.last_status_message, len(new)))
    if errors:
        _report(on_progress, f"Apify: {len(errors)} profiles could not be fetched")
    progress.commit()
    return records, False


def apify_empty_run_message(status_message, asked):
    if "limit" in status_message.lower():
        return (
            f"Apify returned no profiles ({status_message}). Its free plan fetches at "
            f"most 10 profiles per run and {asked} were asked for: set "
            "MAX_PROFILES_PER_RUN=10 in .env, or upgrade the Apify plan."
        )
    detail = f" ({status_message})" if status_message else ""
    return f"Apify returned no profiles for {asked} people{detail}."


def usable(record):
    """A record the app can store: checked here so one odd profile cannot fail
    the run after the others were paid for."""
    from .search import CandidateDataError, normalize_candidate

    try:
        normalize_candidate(record)
    except CandidateDataError:
        return False
    return True


def member_id_of(item):
    from .search import linkedin_member_id

    return linkedin_member_id(item.get("id")) if isinstance(item, dict) else None


# --- LinkedIn Master API (backup) ---------------------------------------------


def _search_linkedin_master(criteria, allowed, gatherer, progress, on_progress):
    from .search import normalize_role_query

    api = dp.LinkedInMaster(use_cache=False)
    role = criteria["technical_role"]
    role_query = normalize_role_query(role)
    cities = dp.search_cities(criteria["work_location"])
    share = dp.per_city_limit(allowed, cities)
    api.budget = 2 * len(cities) * (1 + max_search_pages_per_run()) + 2 * allowed
    notes = []
    first_page_empty = True

    for city in cities:
        geo_key = f"linkedin_master|location|{city}"
        geo_id = progress.state.get(geo_key)
        if not isinstance(geo_id, str) or not geo_id:
            geo_id, _ = api.location_id(city)
            progress.set(geo_key, geo_id)
        key = Progress.key("linkedin_master", role_query, city)
        offset = progress.get(key, 0)
        found_here = 0
        for _ in range(max_search_pages_per_run()):
            _report(on_progress, f"Searching LinkedIn for {role} in {city} (backup source)",
                    stage="search", done=0, stats={"source": "LinkedIn Master API"})
            payload = api.get(
                "/api/people-search",
                {"keyword": role, "locationId": geo_id, "limit": LINKEDIN_MASTER_PAGE_SIZE,
                 "offset": offset},
            )
            hits = [hit for hit in payload.get("people") or [] if isinstance(hit, dict)]
            if hits:
                first_page_empty = False
            for hit in hits:
                if dp.text(hit.get("peopleId")) and gatherer.add(hit.get("url"), hit):
                    found_here += 1
            at_end = len(hits) < LINKEDIN_MASTER_PAGE_SIZE
            if found_here > share:
                progress.set(key, offset)
                break
            if at_end:
                progress.set(key, 0)
                break
            offset += LINKEDIN_MASTER_PAGE_SIZE
            progress.set(key, offset)
            if found_here >= share:
                break

    new = gatherer.new[:allowed]
    records = []
    for position, (normalized, hit) in enumerate(new, start=1):
        _report(on_progress, f"Fetching profile {position} of {len(new)}",
                stage="fetch", done=position - 1, total=len(new),
                stats={"new_people": len(new)})
        record, _, _ = api.fetch_record(hit, notes)
        _record_usage(1)
        if usable(record):
            records.append(record)
    _report(on_progress, f"Fetched {len(records)} profiles", stage="fetch",
            done=len(records), total=max(len(new), 1),
            stats={"profiles_fetched": len(records)})
    progress.commit()
    return records, first_page_empty and not new


# --- entry point ---------------------------------------------------------------

SEARCHERS = {"apify": _search_apify, "linkedin_master": _search_linkedin_master}
LABELS = {"apify": "Apify", "linkedin_master": "LinkedIn Master API"}


def search_api_candidates(
    source, criteria, known_profile_urls, blocked_profile_hashes, on_progress=None
):
    """Same contract as search_linkedin_candidates: candidates + known URLs met."""
    allowed = profiles_allowed_now()
    if allowed <= 0:
        _report(on_progress, "Daily profile limit reached; scoring stored candidates only",
                stage="fetch", done=0, total=0, stats={"daily_limit_reached": True})
        return {"candidates": [], "known_profile_urls": []}

    attempts = [source]
    backup = fallback_source(source)
    if backup:
        attempts.append(backup)
    failures = []
    for position, name in enumerate(attempts):
        gatherer = Gatherer(known_profile_urls, blocked_profile_hashes)
        try:
            records, looked_empty = SEARCHERS[name](
                criteria, allowed, gatherer, Progress(), on_progress
            )
        except dp.ProviderError as error:
            failures.append(str(error))
            if position + 1 < len(attempts):
                _report(on_progress, f"{error} Trying {LABELS[attempts[position + 1]]}.")
                continue
            raise dp.ProviderError(" ".join(failures)) from None
        if looked_empty and position + 1 < len(attempts):
            # Apify has had runs that "succeed" with nothing; a second source
            # tells that apart from a search with no matches.
            _report(
                on_progress,
                f"{LABELS[name]} found nobody; checking with {LABELS[attempts[position + 1]]}.",
            )
            continue
        return {"candidates": records, "known_profile_urls": gatherer.met_known}
    return {"candidates": [], "known_profile_urls": []}

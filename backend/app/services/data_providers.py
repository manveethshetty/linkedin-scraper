"""Adapters for third-party people-data APIs.

Each adapter turns one search (role + location) into candidate records in the
same shape the scraper produced, so ``normalize_candidate`` in ``search.py``
accepts them unchanged:

    name, headline, about, source_url, consent_source, skills,
    current_company, current_role, total_experience_years, work_location,
    employment_history[{company, role, start_date, end_date, duration,
                        location, description}]

None of these adapters open linkedin.com or use a LinkedIn account. API keys
come from the environment and never appear in errors or logs.
"""

import json
import os
import re
import time
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit

import requests

REQUEST_TIMEOUT_SECONDS = 120
LOCATION_NAMES = {
    "Mangaluru": ("Mangaluru", "Mangalore"),
    "Udupi": ("Udupi",),
}
MONTHS = {
    name: index
    for index, names in enumerate(
        (
            ("jan", "january"),
            ("feb", "february"),
            ("mar", "march"),
            ("apr", "april"),
            ("may",),
            ("jun", "june"),
            ("jul", "july"),
            ("aug", "august"),
            ("sep", "sept", "september"),
            ("oct", "october"),
            ("nov", "november"),
            ("dec", "december"),
        ),
        start=1,
    )
    for name in names
}


class ProviderError(Exception):
    pass


class ProviderNotConfigured(ProviderError):
    pass


def locations_for(work_location):
    """City spellings to search for one ``work_location`` value."""
    if work_location == "Both":
        return [*LOCATION_NAMES["Mangaluru"], *LOCATION_NAMES["Udupi"]]
    return list(LOCATION_NAMES[work_location])


def search_cities(work_location):
    """One search per city the app knows (``Both`` means two searches)."""
    if work_location == "Both":
        return ["Mangaluru", "Udupi"]
    return [work_location]


def text(value):
    """A stripped string, or None for anything that is not real text.

    Some providers hide fields on free plans by returning ``true``/``false``
    instead of the value; those become None here.
    """
    if isinstance(value, str):
        value = re.sub(r"\s+", " ", value).strip()
        return value or None
    return None


def month(value):
    """``YYYY-MM`` from the date shapes providers use, or None.

    Handles "2019-05", "2019-05-17", "2019" (taken as January), "May 2019",
    "05/2019", {"year": 2019, "month": 5} and {"year": 2019}.
    """
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, dict):
        year = value.get("year")
        month_value = value.get("month") or 1
        if isinstance(year, str) and year.isdigit():
            year = int(year)
        if isinstance(month_value, str):
            month_value = (
                int(month_value)
                if month_value.isdigit()
                else MONTHS.get(month_value[:3].lower(), 1)
            )
        if isinstance(year, int) and 1900 <= year <= 2100 and 1 <= month_value <= 12:
            return f"{year:04d}-{month_value:02d}"
        return month(value.get("text"))
    if isinstance(value, (int, float)):
        year = int(value)
        return f"{year:04d}-01" if 1900 <= year <= 2100 else None
    value = text(value)
    if not value or value.lower() in {"present", "current", "now"}:
        return None
    match = re.match(r"^(\d{4})-(\d{1,2})", value)
    if match:
        number = int(match.group(2))
        return f"{match.group(1)}-{number:02d}" if 1 <= number <= 12 else None
    match = re.match(r"^(\d{1,2})/(\d{4})$", value)
    if match and 1 <= int(match.group(1)) <= 12:
        return f"{match.group(2)}-{int(match.group(1)):02d}"
    match = re.match(r"^([A-Za-z]+)\.?\s+(\d{4})$", value)
    if match and match.group(1).lower() in MONTHS:
        return f"{match.group(2)}-{MONTHS[match.group(1).lower()]:02d}"
    match = re.fullmatch(r"(\d{4})", value)
    if match:
        return f"{match.group(1)}-01"
    return None


def is_current(end_value):
    """True when a job's end date means "still there"."""
    if end_value is None:
        return True
    if isinstance(end_value, str):
        return end_value.strip().lower() in {"", "present", "current", "now"}
    return False


def years_from_history(history, today=None):
    """Total years worked, counting overlapping jobs once.

    Jobs without a start month are ignored; a job without an end month runs
    to today. Returns None when no job has a start month.
    """
    today = today or date.today()
    now_index = today.year * 12 + today.month - 1
    spans = []
    for entry in history:
        start = entry.get("start_date")
        if not start:
            continue
        start_index = int(start[:4]) * 12 + int(start[5:7]) - 1
        end = entry.get("end_date")
        end_index = (
            int(end[:4]) * 12 + int(end[5:7]) - 1 if end else now_index
        )
        if end_index >= start_index:
            # Inclusive months, as LinkedIn counts them (Jan-Mar is 3 months).
            spans.append((start_index, min(end_index, now_index) + 1))
    if not spans:
        return None
    spans.sort()
    total = 0
    current_start, current_end = spans[0]
    for start_index, end_index in spans[1:]:
        if start_index <= current_end:
            current_end = max(current_end, end_index)
        else:
            total += current_end - current_start
            current_start, current_end = start_index, end_index
    total += current_end - current_start
    return round(total / 12, 1)


def linkedin_profile_url(value):
    """``https://www.linkedin.com/in/<id>`` from the URL forms providers use.

    PDL returns "linkedin.com/in/<id>" without a scheme. Returns None for
    anything that is not a personal profile URL.
    """
    value = text(value)
    if not value:
        return None
    if not re.match(r"^https?://", value, re.IGNORECASE):
        value = "https://" + value
    try:
        parts = urlsplit(value)
    except ValueError:
        return None
    host = (parts.hostname or "").lower()
    if host != "linkedin.com" and not host.endswith(".linkedin.com"):
        return None
    match = re.match(r"^/in/([^/?#]+)", parts.path, re.IGNORECASE)
    if not match:
        return None
    return f"https://www.linkedin.com/in/{match.group(1)}"


def skill_names(values):
    names = []
    for value in values or []:
        if isinstance(value, dict):
            value = value.get("name") or value.get("skill") or value.get("title")
        value = text(value)
        if value and value not in names:
            names.append(value)
    return names


def history_entry(company, role, start, end, location=None, description=None, duration=None):
    return {
        "company": text(company),
        "role": text(role),
        "start_date": month(start),
        "end_date": None if is_current(end) else month(end),
        "duration": text(duration),
        "location": text(location),
        "description": text(description),
    }


def sort_history(history):
    """Most recent first: current jobs, then by start month, newest first."""
    return sorted(
        history,
        key=lambda entry: (
            entry["end_date"] is None and entry["start_date"] is not None,
            entry["start_date"] or "",
        ),
        reverse=True,
    )


def candidate_record(
    *,
    name,
    profile_url,
    source,
    headline=None,
    about=None,
    location=None,
    skills=None,
    history=None,
    current_company=None,
    current_role=None,
    experience_years=None,
):
    history = sort_history(history or [])
    if experience_years is None or isinstance(experience_years, bool):
        experience_years = years_from_history(history)
    elif isinstance(experience_years, (int, float)):
        experience_years = round(float(experience_years), 1)
    else:
        experience_years = None
    current = next(
        (entry for entry in history if entry["end_date"] is None and entry["start_date"]),
        history[0] if history else None,
    )
    return {
        "name": text(name),
        "headline": text(headline),
        "about": text(about),
        "source_url": profile_url,
        "consent_source": f"{source} API",
        "skills": skill_names(skills),
        "current_company": text(current_company) or (current and current["company"]),
        "current_role": text(current_role) or (current and current["role"]),
        "total_experience_years": experience_years,
        "work_location": text(location),
        "employment_history": history,
    }


def request_json(method, url, *, headers=None, params=None, body=None, provider):
    """One HTTP call; errors name the provider and status, never the key."""
    try:
        response = requests.request(
            method,
            url,
            headers=headers,
            params=params,
            json=body,
            timeout=REQUEST_TIMEOUT_SECONDS,
        )
    except requests.RequestException as error:
        raise ProviderError(f"{provider}: request failed ({type(error).__name__}).") from None
    if response.status_code >= 400:
        detail = ""
        try:
            payload = response.json()
            detail = (
                payload.get("error", {}).get("message")
                if isinstance(payload.get("error"), dict)
                else payload.get("error") or payload.get("message") or payload.get("detail")
            )
        except (ValueError, AttributeError):
            detail = response.text[:200]
        detail = f": {detail}" if detail else ""
        raise ProviderError(f"{provider}: HTTP {response.status_code}{detail}")
    try:
        return response.json()
    except ValueError:
        raise ProviderError(f"{provider}: the response was not JSON.") from None


def env_key(name, provider):
    value = os.getenv(name, "").strip()
    if not value:
        raise ProviderNotConfigured(f"{provider}: set {name} in .env.")
    return value


def elapsed_since(started):
    return round(time.monotonic() - started, 1)


def first(mapping, *keys):
    """The first present, non-empty value among ``keys`` (dotted paths allowed)."""
    for key in keys:
        value = mapping
        for part in key.split("."):
            value = value.get(part) if isinstance(value, dict) else None
        if value not in (None, "", [], {}) and not isinstance(value, bool):
            return value
    return None


def per_city_limit(limit, cities):
    return -(-limit // len(cities))


# Responses from paid APIs, so a re-run or a mapping fix costs nothing. Files
# end in .raw.json: privacy.remove_candidate_artifacts deletes any that
# mention a person who asks to be deleted.
CACHE_DIR = Path(__file__).resolve().parents[3] / "output" / "provider-bakeoff" / "cache"


def load_cache(name):
    try:
        return json.loads((CACHE_DIR / name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_cache(name, cache):
    path = CACHE_DIR / name
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(cache, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)


class SearchOutcome:
    def __init__(self, records, raw, credits, notes=None):
        self.records = records
        self.raw = raw
        self.credits = credits
        self.notes = notes or []


class Provider:
    name = ""
    env_vars = ()

    def missing_keys(self):
        return [name for name in self.env_vars if not os.getenv(name, "").strip()]

    def plan(self, criteria, limit):
        raise NotImplementedError

    def search(self, criteria, limit, skip=None):
        """Return a SearchOutcome; ``skip(url)`` is True for blocked people."""
        raise NotImplementedError


# --- People Data Labs: Person Search v5 -------------------------------------
# One call; 1 credit per record returned. Free plans return some fields
# (location among them) as true/false instead of values; text() drops those.


class PeopleDataLabs(Provider):
    name = "pdl"
    env_vars = ("PDL_API_KEY",)
    url = "https://api.peopledatalabs.com/v5/person/search"

    def query(self, criteria):
        cities = [city.lower() for city in locations_for(criteria["work_location"])]
        return {
            "bool": {
                "must": [
                    {"match": {"job_title": {"query": criteria["technical_role"], "operator": "and"}}},
                    {"term": {"location_country": "india"}},
                    {
                        "bool": {
                            "should": [
                                {"terms": {"location_locality": cities}},
                                *({"match_phrase": {"location_name": city}} for city in cities),
                            ],
                            "minimum_should_match": 1,
                        }
                    },
                ]
            }
        }

    def plan(self, criteria, limit):
        return f"1 search call, at most {limit} credits (1 per person returned)."

    def search(self, criteria, limit, skip=None):
        key = env_key("PDL_API_KEY", "PDL")
        payload = request_json(
            "POST",
            self.url,
            headers={"X-Api-Key": key, "Content-Type": "application/json"},
            body={"query": self.query(criteria), "size": limit, "titlecase": True},
            provider="PDL",
        )
        people = payload.get("data") or []
        records = [self.record(person) for person in people]
        notes = [f"{payload.get('total', len(people))} matches in PDL in total."]
        if any(person.get("location_name") is True for person in people):
            notes.append("Location fields are hidden on this plan (returned as true/false).")
        return SearchOutcome(records, payload, f"{len(people)} credits", notes)

    @staticmethod
    def record(person):
        history = [
            history_entry(
                first(job, "company.name"),
                first(job, "title.name"),
                job.get("start_date"),
                job.get("end_date"),
                location=(job.get("location_names") or [None])[0]
                if isinstance(job.get("location_names"), list)
                else None,
                description=job.get("summary"),
            )
            for job in person.get("experience") or []
            if isinstance(job, dict)
        ]
        location = text(person.get("location_name")) or ", ".join(
            value
            for value in (
                text(person.get("location_locality")),
                text(person.get("location_region")),
                text(person.get("location_country")),
            )
            if value
        )
        return candidate_record(
            name=person.get("full_name"),
            profile_url=linkedin_profile_url(person.get("linkedin_url")),
            source="People Data Labs",
            headline=person.get("headline") or person.get("job_title"),
            about=person.get("summary"),
            location=location or None,
            skills=person.get("skills"),
            history=history,
            current_company=person.get("job_company_name"),
            current_role=person.get("job_title"),
            experience_years=person.get("inferred_years_experience"),
        )


# --- Coresignal: multi-source Employee API v2 -------------------------------
# Search (free) returns employee ids; each collect costs 20 credits.


class Coresignal(Provider):
    name = "coresignal"
    env_vars = ("CORESIGNAL_API_KEY",)
    base = "https://api.coresignal.com/cdapi/v2/employee_multi_source"
    credits_per_collect = 20

    def query(self, criteria):
        cities = locations_for(criteria["work_location"])
        return {
            "query": {
                "bool": {
                    "must": [
                        {
                            "match": {
                                "active_experience_title": {
                                    "query": criteria["technical_role"],
                                    "operator": "and",
                                }
                            }
                        },
                        {"match": {"location_country": "India"}},
                        {
                            "bool": {
                                "should": [
                                    {"match_phrase": {"location_full": city}} for city in cities
                                ],
                                "minimum_should_match": 1,
                            }
                        },
                    ]
                }
            }
        }

    def plan(self, criteria, limit):
        return (
            f"1 free search call, then up to {limit} collect calls "
            f"({self.credits_per_collect} credits each, at most {limit * self.credits_per_collect})."
        )

    def search(self, criteria, limit, skip=None):
        headers = {
            "apikey": env_key("CORESIGNAL_API_KEY", "Coresignal"),
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        ids = request_json(
            "POST",
            f"{self.base}/search/es_dsl",
            headers=headers,
            body=self.query(criteria),
            provider="Coresignal",
        )
        if not isinstance(ids, list):
            raise ProviderError("Coresignal: the search did not return a list of ids.")
        raw, records = {"search_ids": ids, "profiles": []}, []
        for employee_id in ids[:limit]:
            profile = request_json(
                "GET", f"{self.base}/collect/{employee_id}", headers=headers, provider="Coresignal"
            )
            raw["profiles"].append(profile)
            records.append(self.record(profile))
        collected = len(raw["profiles"])
        return SearchOutcome(
            records,
            raw,
            f"{collected * self.credits_per_collect} credits",
            [f"The search matched {len(ids)} ids (first page)."],
        )

    @staticmethod
    def record(person):
        history = []
        for job in person.get("experience") or []:
            if not isinstance(job, dict):
                continue
            start = {"year": job.get("date_from_year"), "month": job.get("date_from_month")}
            end = (
                None
                if job.get("active_experience") in (1, True) or not job.get("date_to_year")
                else {"year": job.get("date_to_year"), "month": job.get("date_to_month")}
            )
            entry = history_entry(
                first(job, "company_name", "company.name"),
                job.get("position_title"),
                start if start["year"] else job.get("date_from"),
                end,
                location=job.get("location"),
                description=job.get("description"),
                duration=(
                    f"{job['duration_months']} months"
                    if isinstance(job.get("duration_months"), int)
                    else None
                ),
            )
            history.append(entry)
        months = person.get("total_experience_duration_months")
        return candidate_record(
            name=person.get("full_name"),
            profile_url=linkedin_profile_url(person.get("professional_network_url")),
            source="Coresignal",
            headline=person.get("headline"),
            about=person.get("summary"),
            location=person.get("location_full"),
            skills=person.get("inferred_skills") or person.get("historical_skills"),
            history=history,
            current_role=person.get("active_experience_title"),
            experience_years=months / 12 if isinstance(months, (int, float)) and not isinstance(months, bool) else None,
        )


# --- Apify: harvestapi/linkedin-profile-search ------------------------------
# One synchronous actor run that searches and returns full profiles. The
# actor uses its own infrastructure, not our LinkedIn account. Cost: $0.10 per
# search page (25 profiles) plus about $0.004 per full profile.


class ApifyHarvest(Provider):
    name = "apify"
    env_vars = ("APIFY_API_TOKEN",)
    url = (
        "https://api.apify.com/v2/acts/harvestapi~linkedin-profile-search/"
        "run-sync-get-dataset-items"
    )
    sync_timeout_seconds = 300
    max_charge_usd = 1.0

    def plan(self, criteria, limit):
        mode = os.getenv("APIFY_PROFILE_SCRAPER_MODE", "").strip() or "Full"
        return (
            f'1 actor run (mode "{mode}"), about ${0.10 + 0.004 * limit:.2f}, '
            f"capped at ${self.max_charge_usd:.2f}."
        )

    cache_name = "apify.raw.json"

    def search(self, criteria, limit, skip=None):
        token = env_key("APIFY_API_TOKEN", "Apify")
        body = {
            "currentJobTitles": [criteria["technical_role"]],
            "locations": [
                f"{city}, Karnataka, India" for city in search_cities(criteria["work_location"])
            ],
            "profileScraperMode": os.getenv("APIFY_PROFILE_SCRAPER_MODE", "").strip() or "Full",
            "maxItems": limit,
            "takePages": 1,
        }
        key = json.dumps(body, sort_keys=True)
        cache = load_cache(self.cache_name)
        if key in cache:
            items = cache[key]
            people = [item for item in items if isinstance(item, dict) and item.get("linkedinUrl")]
            return SearchOutcome(
                [self.record(person) for person in people], items, "$0.00 (cached)",
                ["Served from the cache: no Apify run was started."],
            )
        try:
            items = request_json(
                "POST",
                self.url,
                headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
                params={
                    "timeout": self.sync_timeout_seconds,
                    "maxItems": limit,
                    "maxTotalChargeUsd": self.max_charge_usd,
                },
                body=body,
                provider="Apify",
            )
        except ProviderError as error:
            if "HTTP 408" in str(error):
                raise ProviderError(
                    "Apify: the run took over 5 minutes. Try a smaller --limit."
                ) from None
            raise
        if not isinstance(items, list):
            raise ProviderError("Apify: the run did not return a list of profiles.")
        # Blocked people never reach the cache or the results.
        blocked = [
            item for item in items
            if isinstance(item, dict) and skip
            and linkedin_profile_url(item.get("linkedinUrl"))
            and skip(linkedin_profile_url(item.get("linkedinUrl")))
        ]
        items = [item for item in items if not any(item is other for other in blocked)]
        cache[key] = items
        save_cache(self.cache_name, cache)
        people = [item for item in items if isinstance(item, dict) and item.get("linkedinUrl")]
        return SearchOutcome(
            [self.record(person) for person in people],
            items,
            f"about ${0.10 + 0.004 * len(people):.2f}",
        )

    @staticmethod
    def record(person):
        history = [
            history_entry(
                job.get("companyName"),
                job.get("position"),
                job.get("startDate"),
                None
                if is_current(first(job, "endDate.text"))
                and not first(job, "endDate.year")
                else job.get("endDate"),
                location=job.get("location"),
                description=job.get("description"),
                duration=job.get("duration"),
            )
            for job in person.get("experience") or []
            if isinstance(job, dict)
        ]
        job_skills = [
            skill for job in person.get("experience") or [] if isinstance(job, dict)
            for skill in job.get("skills") or []
        ]
        name = " ".join(
            part for part in (text(person.get("firstName")), text(person.get("lastName"))) if part
        )
        return candidate_record(
            name=name or person.get("fullName"),
            profile_url=linkedin_profile_url(person.get("linkedinUrl")),
            source="Apify harvestapi",
            headline=person.get("headline"),
            about=person.get("about"),
            location=first(person, "location.linkedinText", "location.parsed.text"),
            skills=[*(person.get("skills") or []), *job_skills],
            history=history,
        )


# --- Enrich Layer: shared profile mapping ------------------------------------


ENRICHLAYER_PROFILE_URL = "https://enrichlayer.com/api/v2/profile"


def enrichlayer_headers():
    return {"Authorization": f"Bearer {env_key('ENRICHLAYER_API_KEY', 'Enrich Layer')}"}


def enrichlayer_profile(profile_url, headers):
    """Full profile for one URL: 1 credit (cached copy), none when not found."""
    try:
        return request_json(
            "GET",
            ENRICHLAYER_PROFILE_URL,
            headers=headers,
            params={"profile_url": profile_url, "use_cache": "if-present"},
            provider="Enrich Layer",
        )
    except ProviderError as error:
        if "HTTP 404" in str(error):
            return None
        raise


def enrichlayer_record(profile, profile_url, source):
    history = [
        history_entry(
            job.get("company"),
            job.get("title"),
            job.get("starts_at"),
            job.get("ends_at"),
            location=job.get("location"),
            description=job.get("description"),
        )
        for job in profile.get("experiences") or []
        if isinstance(job, dict)
    ]
    location = ", ".join(
        value
        for value in (
            text(profile.get("city")),
            text(profile.get("state")),
            text(profile.get("country_full_name")) or text(profile.get("country")),
        )
        if value
    )
    return candidate_record(
        name=profile.get("full_name"),
        profile_url=linkedin_profile_url(profile_url),
        source=source,
        headline=profile.get("headline") or profile.get("occupation"),
        about=profile.get("summary"),
        location=location or None,
        skills=profile.get("skills"),
        history=history,
    )


def hydrate_with_enrichlayer(urls, skip, source):
    """Profiles for ``urls``, skipping blocked people before paying for them."""
    headers = enrichlayer_headers()
    records, raw, skipped, missing = [], [], 0, 0
    for url in urls:
        if skip and skip(url):
            skipped += 1
            continue
        profile = enrichlayer_profile(url, headers)
        if profile is None:
            missing += 1
            continue
        raw.append(profile)
        records.append(enrichlayer_record(profile, url, source))
    notes = []
    if skipped:
        notes.append(f"{skipped} blocked profiles were not fetched.")
    if missing:
        notes.append(f"{missing} profiles were not found (not charged).")
    return records, raw, notes


# --- Serper (Google) for discovery + Enrich Layer for profiles ---------------


class SerperEnrichLayer(Provider):
    name = "serper_enrichlayer"
    env_vars = ("SERPER_API_KEY", "ENRICHLAYER_API_KEY")
    url = "https://google.serper.dev/search"
    max_pages = 3

    def queries(self, criteria):
        queries = []
        for city in search_cities(criteria["work_location"]):
            spellings = " OR ".join(f'"{name}"' for name in LOCATION_NAMES[city])
            queries.append(f'site:linkedin.com/in "{criteria["technical_role"]}" ({spellings})')
        return queries

    def plan(self, criteria, limit):
        searches = len(self.queries(criteria)) * self.max_pages
        return (
            f"up to {searches} Google searches (1 Serper credit each), then up to "
            f"{limit} Enrich Layer profiles (1 credit each)."
        )

    def discover(self, criteria, limit):
        key = env_key("SERPER_API_KEY", "Serper")
        per_city = per_city_limit(limit, search_cities(criteria["work_location"]))
        urls, raw, searches = [], [], 0
        for query in self.queries(criteria):
            found = []
            for page in range(1, self.max_pages + 1):
                payload = request_json(
                    "POST",
                    self.url,
                    headers={"X-API-KEY": key, "Content-Type": "application/json"},
                    body={"q": query, "gl": "in", "hl": "en", "num": 10, "page": page},
                    provider="Serper",
                )
                searches += 1
                raw.append({"query": query, "page": page, "organic": payload.get("organic", [])})
                results = payload.get("organic") or []
                for result in results:
                    url = linkedin_profile_url(result.get("link"))
                    if url and url not in urls and url not in found:
                        found.append(url)
                if len(found) >= per_city or len(results) < 10:
                    break
            urls.extend(found[:per_city])
        return urls[:limit], raw, searches

    def search(self, criteria, limit, skip=None):
        enrichlayer_headers()  # Fail before spending Serper credits.
        urls, serp_raw, searches = self.discover(criteria, limit)
        records, profiles, notes = hydrate_with_enrichlayer(urls, skip, "Serper + Enrich Layer")
        notes.insert(0, f"Google found {len(urls)} profile URLs.")
        return SearchOutcome(
            records,
            {"google": serp_raw, "profiles": profiles},
            f"{searches} Serper + {len(profiles)} Enrich Layer credits",
            notes,
        )


# --- Enrich Layer Person Search + profiles -----------------------------------
# 3 credits per URL returned. Trial accounts allow at most 10 credits per call,
# so pages hold 3 URLs; ENRICHLAYER_SEARCH_PAGE_SIZE raises that on paid plans.


class EnrichLayerSearch(Provider):
    name = "enrichlayer"
    env_vars = ("ENRICHLAYER_API_KEY",)
    url = "https://enrichlayer.com/api/v2/search/person"

    @staticmethod
    def page_size():
        value = os.getenv("ENRICHLAYER_SEARCH_PAGE_SIZE", "").strip()
        return max(1, min(100, int(value))) if value.isdigit() else 3

    def plan(self, criteria, limit):
        return (
            f"person search pages of {self.page_size()} (3 credits per URL), then up to "
            f"{limit} profiles (1 credit each): at most {limit * 4} credits."
        )

    def search(self, criteria, limit, skip=None):
        headers = enrichlayer_headers()
        per_city = per_city_limit(limit, search_cities(criteria["work_location"]))
        urls, raw = [], []
        for city in search_cities(criteria["work_location"]):
            found = []
            params = {
                "country": "IN",
                "city": " || ".join(LOCATION_NAMES[city]),
                "current_role_title": criteria["technical_role"],
                "page_size": min(self.page_size(), per_city),
            }
            next_url = self.url
            while next_url and len(found) < per_city:
                payload = request_json(
                    "GET", next_url, headers=headers, params=params, provider="Enrich Layer"
                )
                raw.append(payload)
                results = payload.get("results") or []
                if not results:
                    break
                for result in results:
                    url = linkedin_profile_url(result.get("linkedin_profile_url"))
                    if url and url not in urls and url not in found:
                        found.append(url)
                next_url = payload.get("next_page")
                params = None  # next_page already carries the query.
                # Only ever send the key back to Enrich Layer itself.
                if next_url and urlsplit(next_url).hostname not in {"enrichlayer.com", "api.enrichlayer.com"}:
                    next_url = None
            urls.extend(found[:per_city])
        urls = urls[:limit]
        records, profiles, notes = hydrate_with_enrichlayer(urls, skip, "Enrich Layer")
        returned = sum(len(page.get("results") or []) for page in raw)
        return SearchOutcome(
            records,
            {"search": raw, "profiles": profiles},
            f"{returned * 3 + len(profiles)} credits",
            notes,
        )


# --- LinkedIn Master API (RapidAPI, seller "relatedincom") --------------------
# GET /api/lookup/locations -> geo id, GET /api/people-search -> people,
# then per person GET /api/people/{id} (headline, about, location, skills) and
# GET /api/people/{id}/experiences/bulk (whole job history). Every call is one
# RapidAPI request; the free plan allows 5 a month. Responses are cached in
# output/provider-bakeoff/cache/, so a re-run spends nothing on calls it has
# already made, and a hard budget stops the run before it overspends.

LINKEDIN_MASTER_HOST = "linkedin-master-api.p.rapidapi.com"


class LinkedInMaster(Provider):
    name = "linkedin_master"
    env_vars = ("RAPIDAPI_KEY",)
    cache_name = "linkedin-master.raw.json"  # .raw.json: privacy.py deletes it whole.

    def __init__(self, use_cache=True):
        # The app's own searches pass use_cache=False: profiles must be fresh,
        # and nothing personal should linger in output/provider-bakeoff/.
        self.use_cache = use_cache
        self.requests_made = 0
        self.budget = None
        self.remaining = None

    @staticmethod
    def request_budget(cities, limit):
        """Lookups and searches (one each per city) plus at most 2 per person.

        Usually 1 per person: the profile carries the job history unless it
        is long enough for LinkedIn to page it.
        """
        return 2 * len(cities) + 2 * limit

    def plan(self, criteria, limit):
        cities = search_cities(criteria["work_location"])
        cached = len(self.load_cache())
        return (
            f"at most {self.request_budget(cities, limit)} RapidAPI requests: "
            f"{len(cities)} location lookup(s), {len(cities)} search(es), 1-2 per person "
            f"({cached} cached responses are reused for free)."
        )

    def load_cache(self):
        return load_cache(self.cache_name)

    def save_cache(self, cache):
        save_cache(self.cache_name, cache)

    def get(self, path, params=None, clean=None):
        """One cached GET; ``clean`` trims the payload before it is cached."""
        key = path + ("?" + "&".join(f"{k}={params[k]}" for k in sorted(params)) if params else "")
        cache = self.load_cache() if self.use_cache else {}
        if key in cache:
            return cache[key]
        if self.budget is not None and self.requests_made >= self.budget:
            raise ProviderError(
                f"LinkedIn Master: stopped at the budget of {self.budget} requests."
            )
        self.requests_made += 1
        try:
            response = requests.get(
                f"https://{LINKEDIN_MASTER_HOST}{path}",
                headers={
                    "X-RapidAPI-Key": env_key("RAPIDAPI_KEY", "LinkedIn Master"),
                    "X-RapidAPI-Host": LINKEDIN_MASTER_HOST,
                },
                params=params,
                timeout=REQUEST_TIMEOUT_SECONDS,
            )
        except requests.RequestException as error:
            raise ProviderError(
                f"LinkedIn Master: request failed ({type(error).__name__})."
            ) from None
        remaining = response.headers.get("x-ratelimit-requests-remaining")
        if remaining is not None:
            self.remaining = remaining
        try:
            payload = response.json()
        except ValueError:
            payload = None
        if response.status_code >= 400 or not isinstance(payload, dict) or payload.get("error"):
            detail = payload.get("error") or payload.get("message") if isinstance(payload, dict) else None
            raise ProviderError(
                f"LinkedIn Master: HTTP {response.status_code} on {path.split('/')[2]}"
                + (f": {detail}" if detail else "")
            )
        if clean:
            payload = clean(payload)
        if self.use_cache:
            cache[key] = payload
            self.save_cache(cache)
        return payload

    def location_id(self, city):
        payload = self.get("/api/lookup/locations", {"keyword": city, "count": 5})
        names = [name.lower() for name in LOCATION_NAMES[city]]
        locations = [item for item in payload.get("locations") or [] if isinstance(item, dict)]
        for item in locations:
            if any(name in (text(item.get("name")) or "").lower() for name in names):
                return text(item.get("id")), text(item.get("name"))
        raise ProviderError(f"LinkedIn Master: no LinkedIn location found for {city}.")

    def search(self, criteria, limit, skip=None):
        env_key("RAPIDAPI_KEY", "LinkedIn Master")
        cities = search_cities(criteria["work_location"])
        self.budget = self.request_budget(cities, limit)
        per_city = per_city_limit(limit, cities)
        raw = {"searches": [], "profiles": []}
        notes, hits = [], []

        def is_skipped(hit):
            url = linkedin_profile_url(hit.get("url")) if isinstance(hit, dict) else None
            return bool(skip and url and skip(url))

        def drop_blocked(payload):
            # Blocked people never reach the cache, even as a search result.
            people = payload.get("people") or []
            kept = [hit for hit in people if not is_skipped(hit)]
            return {**payload, "people": kept, "blocked_removed": len(people) - len(kept)}

        for city in cities:
            geo_id, geo_name = self.location_id(city)
            notes.append(f"{city} is LinkedIn location {geo_name} ({geo_id}).")
            payload = self.get(
                "/api/people-search",
                {"keyword": criteria["technical_role"], "locationId": geo_id, "limit": per_city},
                clean=drop_blocked,
            )
            raw["searches"].append(payload)
            total = first(payload, "pagination.total", "summary.total")
            notes.append(f"{city}: {total if total is not None else '?'} people match on LinkedIn.")
            hits.extend(
                hit for hit in (payload.get("people") or [])[:per_city] if isinstance(hit, dict)
            )

        records = []
        skipped = sum(payload.get("blocked_removed", 0) for payload in raw["searches"])
        for hit in hits[:limit]:
            url = linkedin_profile_url(hit.get("url"))
            people_id = text(hit.get("peopleId"))
            if not people_id or not url:
                continue
            if is_skipped(hit):
                skipped += 1
                continue
            record, detail, history = self.fetch_record(hit, notes)
            raw["profiles"].append({"detail": detail, "experiences": history})
            records.append(record)
        if skipped:
            notes.append(f"{skipped} blocked profiles were not fetched.")
        if self.remaining is not None:
            notes.append(f"RapidAPI requests left this month: {self.remaining}.")
        return SearchOutcome(records, raw, f"{self.requests_made} requests", notes)

    def fetch_record(self, hit, notes):
        """Candidate record for one search hit: 1 request, 2 for long histories."""
        people_id = text(hit.get("peopleId"))
        detail = self.get(f"/api/people/{people_id}")
        person = detail.get("person") or {}
        experiences = person.get("experiences") or []
        history = None
        # The profile already carries the whole history unless LinkedIn
        # paged it; only then is the second request spent.
        if person.get("hasMoreExperiences") or (
            not experiences and (person.get("totalExperiences") or 0) > 0
        ):
            history = self.get(f"/api/people/{people_id}/experiences/bulk")
            if history.get("experiences"):
                experiences = history["experiences"]
            elif history.get("complete") is False:
                notes.append(f"{people_id}: job history may be incomplete (complete=false).")
        return self.record(hit, person, experiences), detail, history

    @staticmethod
    def history(experiences):
        """GROUP entries (several roles at one company) keep every role and date."""
        entries = []
        for job in experiences or []:
            if not isinstance(job, dict):
                continue
            roles = [role for role in job.get("roles") or [] if isinstance(role, dict)]
            if job.get("type") == "GROUP" and roles:
                for role in roles:
                    entries.append(
                        history_entry(
                            job.get("companyName"),
                            role.get("title"),
                            role.get("startDate"),
                            None if role.get("isCurrent") else role.get("endDate"),
                            location=role.get("location") or job.get("location"),
                            description=role.get("description"),
                            duration=role.get("dateRange"),
                        )
                    )
            else:
                entries.append(
                    history_entry(
                        job.get("companyName"),
                        job.get("title"),
                        job.get("startDate"),
                        None if job.get("isCurrent") else job.get("endDate"),
                        location=job.get("location"),
                        description=job.get("description"),
                        duration=job.get("dateRangeText") or job.get("formattedDuration"),
                    )
                )
        return entries

    def record(self, hit, person, experiences):
        # The profile's own location fields can hold "company · school"; the
        # search result's location is LinkedIn's place name.
        return candidate_record(
            name=person.get("name") or hit.get("name"),
            profile_url=linkedin_profile_url(person.get("profileUrl")) or linkedin_profile_url(hit.get("url")),
            source="LinkedIn Master API",
            headline=person.get("headline") or hit.get("occupation"),
            about=person.get("about"),
            location=hit.get("location") or person.get("location"),
            skills=person.get("skills"),
            history=self.history(experiences),
        )


PROVIDERS = {
    provider.name: provider
    for provider in (
        PeopleDataLabs,
        Coresignal,
        ApifyHarvest,
        SerperEnrichLayer,
        EnrichLayerSearch,
        LinkedInMaster,
    )
}

import json
import os
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services import api_source, candidate_source, data_providers, runs, scraper_status
from app.services.search import normalize_candidate, profile_url_hash

CRITERIA = {"technical_role": "AI Engineer", "minimum_experience": 0, "work_location": "Mangaluru"}
KNOWN = "https://www.linkedin.com/in/known-person"
BLOCKED = "https://www.linkedin.com/in/blocked-person"


def short(slug, total_pages=1):
    return {
        "linkedinUrl": f"https://www.linkedin.com/in/{slug}",
        "_meta": {"pagination": {"totalPages": total_pages}},
    }


def full(slug, asked=None):
    return {
        "originalQuery": {"url": asked or f"https://www.linkedin.com/in/{slug}"},
        "linkedinUrl": f"https://www.linkedin.com/in/{slug}",
        "firstName": slug.title(),
        "headline": "AI Engineer",
        "location": {"linkedinText": "Mangaluru, Karnataka, India"},
        "experience": [
            {"position": "AI Engineer", "companyName": "Acme",
             "startDate": {"month": "Jan", "year": 2024}, "endDate": {"text": "Present"}},
        ],
        "skills": [{"name": "Python"}],
    }


class FakeApify:
    """Stands in for request_json: each actor run returns the next queued result."""

    def __init__(self, searches=(), profiles=(), status="SUCCEEDED"):
        self.queues = {
            api_source.SEARCH_ACTOR: list(searches),
            api_source.PROFILE_ACTOR: list(profiles),
        }
        self.status = status
        self.datasets = {}
        self.runs = []  # (actor, input)
        self.calls = []

    def __call__(self, method, url, *, headers=None, params=None, body=None, provider):
        self.calls.append({"method": method, "url": url, "headers": headers, "params": params})
        if method == "POST" and "/acts/" in url:
            actor = url.split("/acts/")[1].split("/")[0]
            self.runs.append((actor, body))
            dataset = f"ds{len(self.runs)}"
            self.datasets[dataset] = self.queues[actor].pop(0) if self.queues[actor] else []
            return {"data": {"id": f"run{len(self.runs)}", "status": self.status,
                             "defaultDatasetId": dataset}}
        if method == "GET" and "/datasets/" in url:
            return self.datasets[url.split("/datasets/")[1].split("/")[0]]
        raise AssertionError(f"unexpected call {method} {url}")

    def profile_urls_requested(self):
        return [body["urls"] for actor, body in self.runs if actor == api_source.PROFILE_ACTOR]

    def pages_read(self):
        return [body["startPage"] for actor, body in self.runs if actor == api_source.SEARCH_ACTOR]


class ApiSourceTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.output = Path(directory.name)
        for patcher in (
            patch.object(scraper_status, "OUTPUT_DIR", self.output),
            patch.dict(os.environ, {
                "APIFY_API_TOKEN": "apify-secret", "RAPIDAPI_KEY": "rapid-secret",
                "CANDIDATE_FALLBACK_SOURCE": "",
            }),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.messages = []

    def search(self, fake, known=(KNOWN,), blocked=(BLOCKED,), source="apify",
               profiles_to_fetch=50):
        with patch.object(data_providers, "request_json", fake):
            return api_source.search_api_candidates(
                source, CRITERIA, list(known), [profile_url_hash(url) for url in blocked],
                on_progress=lambda message=None, **details: self.messages.append(message),
                profiles_to_fetch=profiles_to_fetch,
            )

    def state(self, name):
        return json.loads((self.output / name).read_text(encoding="utf-8"))

    def test_fetches_profiles_only_for_new_people(self):
        fake = FakeApify(
            searches=[[short("known-person"), short("blocked-person"), short("new-person")]],
            profiles=[[full("new-person")]],
        )
        result = self.search(fake)
        self.assertEqual(fake.profile_urls_requested(), [["https://www.linkedin.com/in/new-person"]])
        self.assertEqual([c["source_url"] for c in result["candidates"]],
                         ["https://www.linkedin.com/in/new-person"])
        self.assertEqual(result["known_profile_urls"], [KNOWN])
        normalize_candidate(result["candidates"][0])
        self.assertEqual(api_source.profiles_used_today(), 1)
        # A short last page means the end of the results: start over next time.
        self.assertEqual(self.state(api_source.PROGRESS_FILE)["apify|ai engineer|Mangaluru"], 1)
        search_input = fake.runs[0][1]
        self.assertEqual(search_input["profileScraperMode"], "Short")
        self.assertEqual(search_input["locations"], ["Mangaluru, Karnataka, India"])
        self.assertEqual(search_input["currentJobTitles"], ["AI Engineer"])

    def test_one_unusable_profile_does_not_fail_the_paid_batch(self):
        nameless = full("nameless-person")
        nameless["firstName"] = None
        fake = FakeApify(
            searches=[[short("new-person"), short("nameless-person")]],
            profiles=[[full("new-person"), nameless]],
        )
        result = self.search(fake, known=(), blocked=())
        self.assertEqual([c["source_url"] for c in result["candidates"]],
                         ["https://www.linkedin.com/in/new-person"])
        self.assertEqual(api_source.profiles_used_today(), 2)  # Apify charged for both
        self.assertIn("Skipped 1 profiles with missing or invalid data", self.messages)

    def test_empty_profile_run_is_an_error_not_zero_new_people(self):
        # Apify's free plan "succeeds" with no results when asked for more
        # than 10 profiles in one run.
        fake = FakeApify(searches=[[short("new-person")]], profiles=[[]])
        with self.assertRaises(data_providers.ProviderError) as raised:
            self.search(fake, known=(), blocked=())
        self.assertIn("no profiles", str(raised.exception))
        self.assertFalse((self.output / api_source.PROGRESS_FILE).exists())

    def test_free_plan_notice_instead_of_profiles_fails_and_keeps_the_page(self):
        # Seen live: asked for 40 profiles, the free plan "succeeded" with a
        # single error item that names none of them. It must not pass as
        # "0 fetched" and move the bookmark past people never stored.
        notice = {"error": "Free users are limited to 10 items per run. "
                           "Please upgrade to a paid plan to scrape more items."}
        fake = FakeApify(
            searches=[[short("new-person"), short("other-person")]],
            profiles=[[notice]],
        )
        with self.assertRaises(data_providers.ProviderError) as raised:
            self.search(fake, known=(), blocked=())
        self.assertIn("enter 10 or fewer", str(raised.exception))
        self.assertIn("Free users are limited to 10 items per run", str(raised.exception))
        self.assertFalse((self.output / api_source.PROGRESS_FILE).exists())

    def test_free_plan_limit_message_says_what_to_change(self):
        message = api_source.apify_empty_run_message("free user item limit exceeded", 20)
        self.assertIn("enter 10 or fewer", message)

    def test_ticked_titles_are_one_combined_search_with_their_own_bookmark(self):
        criteria = {**CRITERIA, "search_titles": ["AI Engineer", "Gen AI Engineer", "LLM Engineer"]}
        fake = FakeApify(
            searches=[[short(f"p{i}", total_pages=3) for i in range(25)]],
            profiles=[[full("p0")]],
        )
        with patch.object(data_providers, "request_json", fake):
            api_source.search_api_candidates(
                "apify", criteria, [], [], on_progress=lambda *a, **k: None,
                profiles_to_fetch=1,
            )
        self.assertEqual(fake.runs[0][1]["currentJobTitles"],
                         ["AI Engineer", "Gen AI Engineer", "LLM Engineer"])
        state = self.state(api_source.PROGRESS_FILE)
        key = "apify|" + api_source.title_set_query(
            "ai engineer", criteria["search_titles"]) + "|Mangaluru"
        self.assertIn(key, state)
        self.assertNotIn("apify|ai engineer|Mangaluru", state)

    def test_title_set_bookmark_names(self):
        plain = api_source.title_set_query("ai engineer", ["AI Engineer"])
        self.assertEqual(plain, "ai engineer")  # bookmarks from before titles still apply
        self.assertEqual(api_source.title_set_query("ai engineer", None), "ai engineer")
        a = api_source.title_set_query("ai engineer", ["AI Engineer", "LLM Engineer", "Gen AI Engineer"])
        b = api_source.title_set_query("ai engineer", ["AI Engineer", "gen ai  engineer", "LLM Engineer"])
        c = api_source.title_set_query("ai engineer", ["AI Engineer", "LLM Engineer"])
        self.assertEqual(a, b)  # order and spelling of the same titles do not matter
        self.assertNotEqual(a, c)
        self.assertTrue(a.startswith("ai engineer+"))

    def test_member_id_urls_keep_their_case_and_results_are_matched_back(self):
        # Short-mode search names people by case-sensitive member id; the
        # profile comes back under the public URL.
        member = "ACwAAFakeMemberIdForTests0123456789"
        hit = {"id": member, "linkedinUrl": f"https://www.linkedin.com/in/{member}",
               "_meta": {"pagination": {"totalPages": 1}}}
        fake = FakeApify(
            searches=[[hit]],
            profiles=[[full("jane-doe", asked=f"https://www.linkedin.com/in/{member}")]],
        )
        result = self.search(fake)
        self.assertEqual(fake.profile_urls_requested(), [[f"https://www.linkedin.com/in/{member}"]])
        [record] = result["candidates"]
        self.assertEqual(record["source_url"], "https://www.linkedin.com/in/jane-doe")
        self.assertEqual(record["linkedin_member_id"], member)
        self.assertEqual(api_source.profiles_used_today(), 1)

    def test_stored_and_blocked_people_are_recognised_by_member_id(self):
        from app.services.search import member_id_url

        stored, blocked = "ACwAAStoredPersonId0123456789", "ACwAABlockedPersonId0123456789"
        hits = [{"id": m, "linkedinUrl": f"https://www.linkedin.com/in/{m}"} for m in (stored, blocked)]
        fake = FakeApify(searches=[hits])
        with patch.object(data_providers, "request_json", fake):
            result = api_source.search_api_candidates(
                "apify", CRITERIA, [member_id_url(stored)],
                [profile_url_hash(member_id_url(blocked))], profiles_to_fetch=10,
            )
        self.assertEqual(fake.profile_urls_requested(), [])
        self.assertEqual(result["known_profile_urls"], [member_id_url(stored)])

    def test_profiles_that_cannot_be_fetched_keep_progress(self):
        member = "ACwAAFakeMemberIdForTests0123456789"
        hit = {"id": member, "linkedinUrl": f"https://www.linkedin.com/in/{member}",
               "_meta": {"pagination": {"totalPages": 9}}}
        failed = {"error": "Profile not found", "status": 404, "free": True,
                  "originalQuery": {"url": f"https://www.linkedin.com/in/{member}"}}
        fake = FakeApify(searches=[[hit] * 25], profiles=[[failed]])
        with self.assertRaises(data_providers.ProviderError) as raised:
            self.search(fake)
        self.assertIn("Profile not found", str(raised.exception))
        self.assertFalse((self.output / api_source.PROGRESS_FILE).exists())
        self.assertEqual(api_source.profiles_used_today(), 0)

    def test_token_is_sent_in_a_header_never_the_url(self):
        fake = FakeApify(searches=[[short("a")]], profiles=[[full("a")]])
        self.search(fake)
        for call in fake.calls:
            self.assertNotIn("apify-secret", call["url"])
            self.assertNotIn("apify-secret", json.dumps(call["params"] or {}))
            self.assertEqual(call["headers"]["Authorization"], "Bearer apify-secret")

    def test_pages_deeper_and_resumes_next_run(self):
        # 25 profiles asked for: one full page plus one spare page per run.
        full_known_page = [short("known-person", total_pages=5)] * 25
        fake = FakeApify(searches=[full_known_page, full_known_page])
        result = self.search(fake, profiles_to_fetch=25)
        self.assertEqual(fake.pages_read(), [1, 2])
        self.assertEqual(result["candidates"], [])
        self.assertEqual(self.state(api_source.PROGRESS_FILE)["apify|ai engineer|Mangaluru"], 3)

        fake = FakeApify(searches=[[short("new-person")]], profiles=[[full("new-person")]])
        self.search(fake)
        self.assertEqual(fake.pages_read(), [3])

    def test_profiles_to_fetch_limits_the_run_and_rereads_a_page_with_people_left(self):
        page = [short(f"p{n}", total_pages=5) for n in range(25)]
        fake = FakeApify(searches=[page], profiles=[[full("p0"), full("p1")]])
        result = self.search(fake, profiles_to_fetch=2)
        self.assertEqual(len(fake.profile_urls_requested()[0]), 2)
        self.assertEqual(len(result["candidates"]), 2)
        # 23 new people are still on page 1, so the next run reads it again.
        self.assertEqual(self.state(api_source.PROGRESS_FILE)["apify|ai engineer|Mangaluru"], 1)

    def test_no_daily_cap(self):
        (self.output / api_source.USAGE_FILE).write_text(
            json.dumps({"date": date.today().isoformat(), "profiles": 900}), encoding="utf-8"
        )
        fake = FakeApify(searches=[[short("new-person")]], profiles=[[full("new-person")]])
        result = self.search(fake, known=(), blocked=())
        self.assertEqual(len(result["candidates"]), 1)
        self.assertEqual(api_source.profiles_used_today(), 901)

    def test_a_run_needs_a_number_of_profiles(self):
        for missing in (None, 0, -3, True, "20"):
            fake = FakeApify()
            with self.assertRaises(data_providers.ProviderError) as raised:
                self.search(fake, profiles_to_fetch=missing)
            self.assertIn("how many profiles", str(raised.exception))
            self.assertEqual(fake.calls, [])

    def test_pages_and_charge_limit_scale_with_the_number(self):
        self.assertEqual(api_source.pages_per_city(1, 25), 2)
        self.assertEqual(api_source.pages_per_city(100, 25), 5)
        self.assertEqual(api_source.pages_per_city(5000, 25), api_source.MAX_RESULT_PAGES)
        self.assertEqual(api_source.profile_charge_limit(300), 1.44)
        # Small fetches keep the APIFY_MAX_CHARGE_USD floor ($1); large ones go above it.
        fake = FakeApify(searches=[[short("a")]], profiles=[[full("a")]])
        self.search(fake, known=(), blocked=())
        charges = [call["params"]["maxTotalChargeUsd"] for call in fake.calls
                   if call["method"] == "POST" and "/acts/" in call["url"]]
        self.assertEqual(charges, [1.0, 1.0])
        with patch.object(data_providers, "request_json", fake):
            api_source.ApifyClient().run(api_source.PROFILE_ACTOR, {"urls": []},
                                         max_charge_usd=api_source.profile_charge_limit(400))
        self.assertEqual(fake.calls[-2]["params"]["maxTotalChargeUsd"], 1.92)

    def test_yesterdays_usage_does_not_count(self):
        (self.output / api_source.USAGE_FILE).write_text(
            json.dumps({"date": "2000-01-01", "profiles": 50}), encoding="utf-8"
        )
        self.assertEqual(api_source.profiles_used_today(), 0)

    def test_failed_profile_run_keeps_progress_for_a_retry(self):
        (self.output / api_source.PROGRESS_FILE).write_text(
            json.dumps({"apify|ai engineer|Mangaluru": 4}), encoding="utf-8"
        )

        class FailingProfiles(FakeApify):
            def __call__(self, method, url, **kwargs):
                if method == "POST" and api_source.PROFILE_ACTOR in url:
                    raise data_providers.ProviderError("Apify: HTTP 402: not enough credit")
                return super().__call__(method, url, **kwargs)

        fake = FailingProfiles(searches=[[short("a", total_pages=9)] * 25])
        with self.assertRaises(data_providers.ProviderError):
            self.search(fake)
        self.assertEqual(self.state(api_source.PROGRESS_FILE)["apify|ai engineer|Mangaluru"], 4)
        self.assertEqual(api_source.profiles_used_today(), 0)

    def test_run_that_does_not_succeed_is_an_error(self):
        fake = FakeApify(searches=[[short("a")]], status="FAILED")
        with self.assertRaises(data_providers.ProviderError) as raised:
            self.search(fake)
        self.assertIn("FAILED", str(raised.exception))

    def linkedin_master_get(self, calls):
        answers = {
            "/api/lookup/locations": {"locations": [{"id": "114181430", "name": "Mangaluru, Karnataka, India"}]},
            "/api/people-search": {"people": [
                {"url": KNOWN, "peopleId": "known-person"},
                {"url": "https://www.linkedin.com/in/backup-person", "peopleId": "backup-person",
                 "location": "Mangaluru, Karnataka, India"},
            ]},
            "/api/people/backup-person": {"person": {
                "name": "Backup Person", "headline": "AI Engineer",
                "experiences": [{"type": "FLAT", "title": "AI Engineer", "companyName": "Beta",
                                 "startDate": "Jan 2023", "isCurrent": True}],
                "skills": [{"name": "PyTorch"}],
            }},
        }

        class Response:
            status_code = 200
            headers = {}

            def __init__(self, payload):
                self.payload = payload

            def json(self):
                return self.payload

        def fake_get(url, headers=None, params=None, timeout=None):
            path = url.split("p.rapidapi.com", 1)[1]
            calls.append((path, params))
            return Response(answers[path])

        return fake_get

    def test_falls_back_to_linkedin_master_when_apify_fails(self):
        os.environ["CANDIDATE_FALLBACK_SOURCE"] = "linkedin_master"
        fake = FakeApify(searches=[[short("a")]], status="FAILED")
        calls = []
        with patch.object(data_providers.requests, "get", self.linkedin_master_get(calls)):
            result = self.search(fake)
        self.assertEqual([c["name"] for c in result["candidates"]], ["Backup Person"])
        self.assertEqual(result["known_profile_urls"], [KNOWN])
        self.assertNotIn("/api/people/known-person", [path for path, _ in calls])
        self.assertTrue(any("Trying LinkedIn Master API" in m for m in self.messages))
        normalize_candidate(result["candidates"][0])
        # The location id is remembered, so later runs skip the lookup.
        self.assertEqual(
            self.state(api_source.PROGRESS_FILE)["linkedin_master|location|Mangaluru"], "114181430"
        )

    def test_empty_apify_search_is_checked_with_the_backup(self):
        os.environ["CANDIDATE_FALLBACK_SOURCE"] = "linkedin_master"
        fake = FakeApify(searches=[[]])
        calls = []
        with patch.object(data_providers.requests, "get", self.linkedin_master_get(calls)):
            result = self.search(fake)
        self.assertEqual(len(result["candidates"]), 1)
        self.assertTrue(any("found nobody" in m for m in self.messages))

    def test_without_a_backup_an_empty_search_is_just_empty(self):
        fake = FakeApify(searches=[[]])
        result = self.search(fake)
        self.assertEqual(result, {"candidates": [], "known_profile_urls": []})


class SourceSelectionTests(unittest.TestCase):
    def test_default_source_is_apify_and_gets_the_number(self):
        with patch.dict(os.environ, {"CANDIDATE_SOURCE": ""}), patch(
            "app.services.api_source.search_api_candidates",
            return_value={"candidates": [], "known_profile_urls": []},
        ) as api:
            candidate_source.search_candidates(CRITERIA, [], [], profiles_to_fetch=120)
        self.assertEqual(api.call_args.args[0], "apify")
        self.assertEqual(api.call_args.kwargs["profiles_to_fetch"], 120)

    def test_the_removed_playwright_scraper_is_a_configuration_error(self):
        with patch.dict(os.environ, {"CANDIDATE_SOURCE": "linkedin_scraper"}):
            with self.assertRaises(candidate_source.CandidateSourceError) as raised:
                candidate_source.search_candidates(CRITERIA, [], [], profiles_to_fetch=5)
        self.assertIn("apify", str(raised.exception))

    def test_unknown_source_is_an_error(self):
        with patch.dict(os.environ, {"CANDIDATE_SOURCE": "magic"}):
            with self.assertRaises(candidate_source.CandidateSourceError):
                candidate_source.search_candidates(CRITERIA, [], [])

    def test_provider_errors_become_candidate_source_errors(self):
        with patch.dict(os.environ, {"CANDIDATE_SOURCE": "apify"}), patch(
            "app.services.api_source.search_api_candidates",
            side_effect=data_providers.ProviderError("Apify: HTTP 401: invalid token"),
        ):
            with self.assertRaises(candidate_source.CandidateSourceError) as raised:
                candidate_source.search_candidates(CRITERIA, [], [])
        self.assertIn("invalid token", str(raised.exception))

    def test_starting_message_names_the_source(self):
        with patch.dict(os.environ, {"CANDIDATE_SOURCE": "apify"}):
            self.assertEqual(runs._starting_message(), "Starting the candidate search (Apify)")

    def test_status_reports_api_usage(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(
            scraper_status, "OUTPUT_DIR", Path(directory)
        ), patch.dict(os.environ, {"CANDIDATE_SOURCE": "apify"}):
            (Path(directory) / api_source.USAGE_FILE).write_text(
                json.dumps({"date": date.today().isoformat(), "profiles": 7}), encoding="utf-8"
            )
            self.assertEqual(scraper_status.profiles_used_today(), 7)


if __name__ == "__main__":
    unittest.main()

import json
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services import data_providers, privacy
from app.services.search import normalize_candidate


class DateHelperTests(unittest.TestCase):
    def test_month_reads_provider_date_shapes(self):
        cases = {
            "2019-05": "2019-05",
            "2019-05-17": "2019-05",
            "2019": "2019-01",
            "May 2019": "2019-05",
            "Sept 2021": "2021-09",
            "05/2019": "2019-05",
            2020: "2020-01",
            "Present": None,
            "": None,
            None: None,
            True: None,
            "2019-13": None,
        }
        for value, expected in cases.items():
            with self.subTest(value=value):
                self.assertEqual(data_providers.month(value), expected)
        self.assertEqual(data_providers.month({"year": 2018, "month": 3}), "2018-03")
        self.assertEqual(data_providers.month({"year": 2018}), "2018-01")
        self.assertEqual(data_providers.month({"month": "Mar", "year": "2018"}), "2018-03")
        self.assertEqual(data_providers.month({"text": "Mar 2018"}), "2018-03")

    def test_years_from_history_counts_overlaps_once(self):
        history = [
            {"start_date": "2020-01", "end_date": "2021-12"},
            {"start_date": "2021-01", "end_date": "2022-12"},  # overlaps one year
            {"start_date": "2024-01", "end_date": None},  # still there
            {"start_date": None, "end_date": "2010-01"},  # ignored
        ]
        years = data_providers.years_from_history(history, today=date(2024, 12, 1))
        self.assertEqual(years, 4.0)  # 2020-2022 (3 years) + 2024 (12 months)
        self.assertIsNone(data_providers.years_from_history([{"start_date": None}]))


class RecordTests(unittest.TestCase):
    def test_linkedin_profile_url_accepts_only_personal_profiles(self):
        self.assertEqual(
            data_providers.linkedin_profile_url("linkedin.com/in/asha-rao"),
            "https://www.linkedin.com/in/asha-rao",
        )
        self.assertEqual(
            data_providers.linkedin_profile_url("https://in.linkedin.com/in/asha-rao/?trk=x"),
            "https://www.linkedin.com/in/asha-rao",
        )
        self.assertIsNone(data_providers.linkedin_profile_url("https://www.linkedin.com/company/x"))
        self.assertIsNone(data_providers.linkedin_profile_url("https://example.com/in/x"))
        self.assertIsNone(data_providers.linkedin_profile_url(True))

    def test_candidate_record_passes_normalize_candidate(self):
        record = data_providers.candidate_record(
            name=" Asha Rao ",
            profile_url="https://www.linkedin.com/in/asha-rao",
            source="Test",
            headline="Data Analyst at Acme",
            location="Mangaluru, Karnataka, India",
            skills=["SQL", {"name": "Python"}, "SQL", True],
            history=[
                data_providers.history_entry("Acme", "Analyst", "2019-01", "2020-12"),
                data_providers.history_entry("Acme", "Data Analyst", "2021-01", "Present"),
            ],
        )
        candidate = normalize_candidate(record)
        self.assertEqual(candidate["name"], "Asha Rao")
        self.assertEqual(candidate["skills"], ["SQL", "Python"])
        self.assertEqual(candidate["current_role"], "Data Analyst")
        self.assertEqual(candidate["current_company"], "Acme")
        # Both roles at one company stay as separate entries with their dates.
        self.assertEqual(
            [(entry["role"], entry["start_date"], entry["end_date"]) for entry in candidate["employment_history"]],
            [("Data Analyst", "2021-01", None), ("Analyst", "2019-01", "2020-12")],
        )
        self.assertIsNotNone(candidate["total_experience_years"])

    def test_provider_years_win_over_computed_years(self):
        record = data_providers.candidate_record(
            name="A", profile_url="https://www.linkedin.com/in/a", source="Test",
            history=[data_providers.history_entry("X", "Y", "2010-01", "2011-01")],
            experience_years=7,
        )
        self.assertEqual(record["total_experience_years"], 7.0)

    def test_errors_never_include_the_api_key(self):
        class Response:
            status_code = 401
            text = "bad"

            def json(self):
                return {"error": {"message": "Invalid API key"}}

        with patch.object(data_providers.requests, "request", return_value=Response()):
            with self.assertRaises(data_providers.ProviderError) as raised:
                data_providers.request_json(
                    "GET", "https://api.example.com", headers={"X-Api-Key": "secret-123"},
                    provider="Example",
                )
        self.assertIn("HTTP 401", str(raised.exception))
        self.assertNotIn("secret-123", str(raised.exception))


CRITERIA = {"technical_role": "Data Analyst", "minimum_experience": 2, "work_location": "Mangaluru"}


class FakeHttp:
    """Answers request_json calls from a list of (method, url-fragment, payload)."""

    def __init__(self, answers):
        self.answers = list(answers)
        self.calls = []

    def __call__(self, method, url, *, headers=None, params=None, body=None, provider):
        self.calls.append({"method": method, "url": url, "headers": headers, "params": params, "body": body})
        for index, (want_method, fragment, payload) in enumerate(self.answers):
            if want_method == method and fragment in url:
                del self.answers[index]
                if isinstance(payload, Exception):
                    raise payload
                return payload
        raise AssertionError(f"unexpected call {method} {url}")


class ProviderAdapterTests(unittest.TestCase):
    def run_provider(self, provider, answers, env, skip=None, limit=10):
        fake = FakeHttp(answers)
        with patch.dict(data_providers.os.environ, env), patch.object(
            data_providers, "request_json", fake
        ):
            outcome = provider.search(CRITERIA, limit, skip=skip)
        for record in outcome.records:
            normalize_candidate(record)  # Every record must be storable.
        return outcome, fake

    def test_pdl_maps_person_search_records(self):
        payload = {
            "status": 200,
            "total": 1,
            "data": [
                {
                    "full_name": "Asha Rao",
                    "linkedin_url": "linkedin.com/in/asha-rao",
                    "headline": "Data Analyst",
                    "summary": "SQL and dashboards",
                    "location_name": "Mangalore, Karnataka, India",
                    "job_title": "Data Analyst",
                    "job_company_name": "Acme",
                    "inferred_years_experience": 3,
                    "skills": ["sql", "python"],
                    "experience": [
                        {"company": {"name": "Acme"}, "title": {"name": "Data Analyst"},
                         "start_date": "2022-04", "end_date": None, "location_names": ["mangalore, karnataka, india"],
                         "summary": "Reports"},
                        {"company": {"name": "Beta"}, "title": {"name": "Intern"},
                         "start_date": "2021", "end_date": "2021-12"},
                    ],
                }
            ],
        }
        outcome, fake = self.run_provider(
            data_providers.PeopleDataLabs(), [("POST", "peopledatalabs.com", payload)], {"PDL_API_KEY": "k"}
        )
        self.assertEqual(fake.calls[0]["headers"]["X-Api-Key"], "k")
        self.assertEqual(fake.calls[0]["body"]["size"], 10)
        person = outcome.records[0]
        self.assertEqual(person["source_url"], "https://www.linkedin.com/in/asha-rao")
        self.assertEqual(person["total_experience_years"], 3.0)
        self.assertEqual(person["work_location"], "Mangalore, Karnataka, India")
        self.assertEqual(
            [(job["company"], job["start_date"], job["end_date"]) for job in person["employment_history"]],
            [("Acme", "2022-04", None), ("Beta", "2021-01", "2021-12")],
        )
        self.assertEqual(outcome.credits, "1 credits")

    def test_pdl_free_plan_booleans_become_missing(self):
        payload = {"data": [{"full_name": "A", "linkedin_url": "linkedin.com/in/a",
                             "location_name": True, "location_locality": True, "location_country": "india"}]}
        outcome, _ = self.run_provider(
            data_providers.PeopleDataLabs(), [("POST", "peopledatalabs.com", payload)], {"PDL_API_KEY": "k"}
        )
        self.assertEqual(outcome.records[0]["work_location"], "india")
        self.assertTrue(any("hidden" in note for note in outcome.notes))

    def test_coresignal_searches_then_collects(self):
        profile = {
            "full_name": "Ravi Shetty",
            "professional_network_url": "https://www.linkedin.com/in/ravi-shetty",
            "headline": "Analyst",
            "location_full": "Mangaluru, Karnataka, India",
            "inferred_skills": ["Excel", "SQL"],
            "active_experience_title": "Data Analyst",
            "total_experience_duration_months": 30,
            "experience": [
                {"position_title": "Data Analyst", "company_name": "Acme", "active_experience": 1,
                 "date_from_year": 2024, "date_from_month": 6, "date_to_year": None, "duration_months": 6},
                {"position_title": "Junior Analyst", "company_name": "Acme", "active_experience": 0,
                 "date_from_year": 2022, "date_from_month": 6, "date_to_year": 2024, "date_to_month": 5},
            ],
        }
        outcome, fake = self.run_provider(
            data_providers.Coresignal(),
            [("POST", "/search/es_dsl", [11, 12, 13]), ("GET", "/collect/11", profile), ("GET", "/collect/12", profile)],
            {"CORESIGNAL_API_KEY": "k"},
            limit=2,
        )
        self.assertEqual(fake.calls[0]["headers"]["apikey"], "k")
        self.assertEqual(len(fake.calls), 3)  # Only `limit` collects are paid for.
        person = outcome.records[0]
        self.assertEqual(person["total_experience_years"], 2.5)
        self.assertEqual(person["current_role"], "Data Analyst")
        self.assertEqual(
            [(job["role"], job["start_date"], job["end_date"]) for job in person["employment_history"]],
            [("Data Analyst", "2024-06", None), ("Junior Analyst", "2022-06", "2024-05")],
        )
        self.assertEqual(outcome.credits, "40 credits")

    def test_apify_rerun_comes_from_cache_and_drops_blocked(self):
        items = [
            {"firstName": "A", "lastName": "B", "linkedinUrl": "https://www.linkedin.com/in/ab"},
            {"firstName": "X", "linkedinUrl": "https://www.linkedin.com/in/blocked-person"},
        ]
        with tempfile.TemporaryDirectory() as directory, patch.object(
            data_providers, "CACHE_DIR", Path(directory)
        ):
            first, fake = self.run_provider(
                data_providers.ApifyHarvest(), [("POST", "harvestapi", items)],
                {"APIFY_API_TOKEN": "t"}, skip=lambda url: url.endswith("/blocked-person"),
            )
            second, fake_again = self.run_provider(
                data_providers.ApifyHarvest(), [], {"APIFY_API_TOKEN": "t"}
            )
            cache_text = (Path(directory) / "apify.raw.json").read_text(encoding="utf-8")
        self.assertEqual(len(fake.calls), 1)
        self.assertEqual(fake_again.calls, [])  # No second paid run.
        self.assertEqual([r["source_url"] for r in second.records], ["https://www.linkedin.com/in/ab"])
        self.assertNotIn("blocked-person", cache_text)

    def test_apify_maps_full_profiles(self):
        items = [
            {
                "firstName": "Neha", "lastName": "Pai",
                "linkedinUrl": "https://www.linkedin.com/in/neha-pai",
                "headline": "Data Analyst at Acme",
                "about": "Power BI",
                "location": {"linkedinText": "Udupi, Karnataka, India"},
                "experience": [
                    {"position": "Data Analyst", "companyName": "Acme",
                     "startDate": {"month": "Jan", "year": 2023, "text": "Jan 2023"},
                     "endDate": {"text": "Present"}, "skills": ["Power BI"]},
                    {"position": "Analyst", "companyName": "Beta",
                     "startDate": {"month": "Mar", "year": 2020, "text": "Mar 2020"},
                     "endDate": {"month": "Dec", "year": 2022, "text": "Dec 2022"}},
                ],
                "skills": [{"name": "SQL"}],
            }
        ]
        with tempfile.TemporaryDirectory() as directory, patch.object(
            data_providers, "CACHE_DIR", Path(directory)
        ):
            outcome, fake = self.run_provider(
                data_providers.ApifyHarvest(), [("POST", "harvestapi~linkedin-profile-search", items)],
                {"APIFY_API_TOKEN": "t"},
            )
        call = fake.calls[0]
        self.assertEqual(call["headers"]["Authorization"], "Bearer t")
        self.assertNotIn("token", call["params"])  # Never in the URL.
        self.assertEqual(call["body"]["locations"], ["Mangaluru, Karnataka, India"])
        person = outcome.records[0]
        self.assertEqual(person["name"], "Neha Pai")
        self.assertEqual(person["skills"], ["SQL", "Power BI"])
        self.assertEqual(
            [(job["start_date"], job["end_date"]) for job in person["employment_history"]],
            [("2023-01", None), ("2020-03", "2022-12")],
        )

    def enrichlayer_profile(self, url_name):
        return {
            "full_name": url_name.title(),
            "headline": "Data Analyst",
            "city": "Mangaluru", "state": "Karnataka", "country_full_name": "India",
            "experiences": [
                {"company": "Acme", "title": "Data Analyst",
                 "starts_at": {"day": 1, "month": 2, "year": 2021}, "ends_at": None},
            ],
        }

    def test_serper_finds_urls_and_skips_blocked_before_paying(self):
        organic = {"organic": [
            {"link": "https://in.linkedin.com/in/asha"},
            {"link": "https://www.linkedin.com/company/acme"},
            {"link": "https://www.linkedin.com/in/blocked-person"},
            {"link": "https://www.linkedin.com/in/asha/"},
        ]}
        outcome, fake = self.run_provider(
            data_providers.SerperEnrichLayer(),
            [("POST", "serper.dev", organic), ("GET", "enrichlayer.com/api/v2/profile", self.enrichlayer_profile("asha"))],
            {"SERPER_API_KEY": "s", "ENRICHLAYER_API_KEY": "e"},
            skip=lambda url: url.endswith("/blocked-person"),
        )
        self.assertIn('site:linkedin.com/in "Data Analyst"', fake.calls[0]["body"]["q"])
        profile_calls = [call for call in fake.calls if "enrichlayer" in call["url"]]
        self.assertEqual(len(profile_calls), 1)
        self.assertEqual(profile_calls[0]["params"]["use_cache"], "if-present")
        self.assertEqual(outcome.records[0]["work_location"], "Mangaluru, Karnataka, India")
        self.assertTrue(any("blocked" in note for note in outcome.notes))

    def test_enrichlayer_profile_not_found_is_skipped(self):
        not_found = data_providers.ProviderError("Enrich Layer: HTTP 404")
        outcome, _ = self.run_provider(
            data_providers.SerperEnrichLayer(),
            [("POST", "serper.dev", {"organic": [{"link": "https://www.linkedin.com/in/gone"}]}),
             ("GET", "enrichlayer.com/api/v2/profile", not_found)],
            {"SERPER_API_KEY": "s", "ENRICHLAYER_API_KEY": "e"},
        )
        self.assertEqual(outcome.records, [])

    def test_enrichlayer_search_pages_and_never_sends_key_elsewhere(self):
        first_page = {"results": [{"linkedin_profile_url": "https://www.linkedin.com/in/one"}],
                      "next_page": "https://evil.example.com/next"}
        outcome, fake = self.run_provider(
            data_providers.EnrichLayerSearch(),
            [("GET", "/search/person", first_page),
             ("GET", "enrichlayer.com/api/v2/profile", self.enrichlayer_profile("one"))],
            {"ENRICHLAYER_API_KEY": "e"},
        )
        self.assertFalse(any("evil" in call["url"] for call in fake.calls))
        self.assertEqual(fake.calls[0]["params"]["city"], "Mangaluru || Mangalore")
        self.assertEqual(fake.calls[0]["params"]["page_size"], 3)
        self.assertEqual(outcome.credits, "4 credits")

    def test_missing_key_is_reported_before_any_call(self):
        with patch.dict(data_providers.os.environ, {"SERPER_API_KEY": "s", "ENRICHLAYER_API_KEY": ""}):
            with self.assertRaises(data_providers.ProviderNotConfigured):
                data_providers.SerperEnrichLayer().search(CRITERIA, 5)


class FakeResponse:
    def __init__(self, payload, status=200, remaining="3"):
        self.payload = payload
        self.status_code = status
        self.headers = {"x-ratelimit-requests-remaining": remaining}

    def json(self):
        return self.payload


LM_SEARCH = {
    "success": True,
    "pagination": {"total": 120},
    "people": [
        {"name": "Asha Rao", "occupation": "Data Analyst at Acme", "location": "Mangaluru, Karnataka, India",
         "url": "https://www.linkedin.com/in/asha-rao", "peopleId": "asha-rao"},
        {"name": "Blocked", "url": "https://www.linkedin.com/in/blocked-person", "peopleId": "blocked-person"},
    ],
}
LM_DETAIL = {
    "success": True,
    "person": {"name": "Asha Rao", "headline": "Data Analyst at Acme",
               "location": "Acme · Some College",  # Not a place: the search hit's location wins.
               "hasMoreExperiences": True, "totalExperiences": 3, "experiences": [],
               "about": "Dashboards and SQL", "profileUrl": "https://www.linkedin.com/in/asha-rao",
               "skills": [{"name": "SQL", "endorsementCount": 4}, {"name": "Power BI"}]},
    "source": "live",
}
LM_EXPERIENCES = {
    "success": True,
    "complete": True,
    "experiences": [
        {"type": "GROUP", "companyName": "Acme", "isCurrent": True, "roles": [
            {"title": "Data Analyst", "startDate": "Jan 2023", "endDate": "", "isCurrent": True},
            {"title": "Junior Analyst", "startDate": "Jun 2021", "endDate": "Dec 2022", "isCurrent": False},
        ]},
        {"type": "FLAT", "title": "Intern", "companyName": "Beta", "startDate": "Jan 2021",
         "endDate": "May 2021", "isCurrent": False, "location": "Udupi"},
    ],
}


class LinkedInMasterTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.cache_dir = Path(directory.name)
        patcher = patch.object(data_providers, "CACHE_DIR", self.cache_dir)
        patcher.start()
        self.addCleanup(patcher.stop)
        env = patch.dict(data_providers.os.environ, {"RAPIDAPI_KEY": "rk"})
        env.start()
        self.addCleanup(env.stop)

    def answers(self):
        return {
            "/api/lookup/locations": {"success": True, "locations": [
                {"id": "999", "name": "Bengaluru, Karnataka, India"},
                {"id": "123", "name": "Mangaluru, Karnataka, India"},
            ]},
            "/api/people-search": LM_SEARCH,
            "/api/people/asha-rao": LM_DETAIL,
            "/api/people/asha-rao/experiences/bulk": LM_EXPERIENCES,
        }

    def run_search(self, limit=2):
        answers = self.answers()
        calls = []

        def fake_get(url, headers=None, params=None, timeout=None):
            path = url.split("p.rapidapi.com", 1)[1]
            calls.append({"path": path, "headers": headers, "params": params})
            return FakeResponse(answers[path])

        with patch.object(data_providers.requests, "get", side_effect=fake_get):
            outcome = data_providers.LinkedInMaster().search(
                CRITERIA, limit, skip=lambda url: url.endswith("/blocked-person")
            )
        return outcome, calls

    def test_one_person_uses_four_requests_and_maps_grouped_roles(self):
        outcome, calls = self.run_search(limit=1)
        self.assertEqual(
            [call["path"] for call in calls],
            ["/api/lookup/locations", "/api/people-search", "/api/people/asha-rao",
             "/api/people/asha-rao/experiences/bulk"],
        )
        self.assertEqual(calls[1]["params"], {"keyword": "Data Analyst", "locationId": "123", "limit": 1})
        self.assertEqual(calls[0]["headers"]["X-RapidAPI-Key"], "rk")
        candidate = normalize_candidate(outcome.records[0])
        self.assertEqual(candidate["skills"], ["SQL", "Power BI"])
        self.assertEqual(candidate["about"], "Dashboards and SQL")
        self.assertEqual(
            [(job["company"], job["role"], job["start_date"], job["end_date"]) for job in candidate["employment_history"]],
            [("Acme", "Data Analyst", "2023-01", None),
             ("Acme", "Junior Analyst", "2021-06", "2022-12"),
             ("Beta", "Intern", "2021-01", "2021-05")],
        )
        self.assertEqual(outcome.credits, "4 requests")
        self.assertTrue(any("left this month: 3" in note for note in outcome.notes))

    def test_history_in_the_profile_saves_the_second_request(self):
        detail = {"success": True, "person": {
            **LM_DETAIL["person"], "hasMoreExperiences": False,
            "experiences": LM_EXPERIENCES["experiences"],
        }}
        answers = self.answers()
        answers["/api/people/asha-rao"] = detail
        calls = []

        def fake_get(url, headers=None, params=None, timeout=None):
            path = url.split("p.rapidapi.com", 1)[1]
            calls.append(path)
            return FakeResponse(answers[path])

        with patch.object(data_providers.requests, "get", side_effect=fake_get):
            outcome = data_providers.LinkedInMaster().search(CRITERIA, 1)
        self.assertNotIn("/api/people/asha-rao/experiences/bulk", calls)
        self.assertEqual(outcome.credits, "3 requests")
        candidate = normalize_candidate(outcome.records[0])
        self.assertEqual(len(candidate["employment_history"]), 3)
        self.assertEqual(candidate["work_location"], "Mangaluru, Karnataka, India")

    def test_rerun_is_served_from_cache_without_requests(self):
        self.run_search(limit=1)
        outcome, calls = self.run_search(limit=1)
        self.assertEqual(calls, [])
        self.assertEqual(outcome.credits, "0 requests")
        self.assertEqual(len(outcome.records), 1)

    def test_blocked_people_are_neither_fetched_nor_cached(self):
        outcome, calls = self.run_search(limit=2)
        self.assertNotIn("/api/people/blocked-person", [call["path"] for call in calls])
        cache_text = (self.cache_dir / "linkedin-master.raw.json").read_text(encoding="utf-8")
        self.assertNotIn("blocked-person", cache_text)
        self.assertTrue(any("1 blocked" in note for note in outcome.notes))

    def test_budget_stops_before_overspending(self):
        provider = data_providers.LinkedInMaster()
        provider.budget, provider.requests_made = 4, 4
        with self.assertRaises(data_providers.ProviderError) as raised:
            provider.get("/api/people/x")
        self.assertIn("budget", str(raised.exception))

    def test_quota_error_is_reported_without_the_key(self):
        with patch.object(
            data_providers.requests, "get",
            return_value=FakeResponse({"message": "You have exceeded the MONTHLY quota"}, status=429),
        ):
            with self.assertRaises(data_providers.ProviderError) as raised:
                data_providers.LinkedInMaster().get("/api/lookup/locations", {"keyword": "x"})
        self.assertIn("HTTP 429", str(raised.exception))
        self.assertIn("quota", str(raised.exception))
        self.assertNotIn("rk", str(raised.exception).replace("Linked", ""))


class BakeoffPrivacyTests(unittest.TestCase):
    def test_deletion_cleans_bakeoff_files(self):
        profile_url = "https://www.linkedin.com/in/example"
        with tempfile.TemporaryDirectory() as directory:
            output_dir = Path(directory)
            run_dir = output_dir / "provider-bakeoff" / "20261216-120000"
            run_dir.mkdir(parents=True)
            normalized = run_dir / "pdl.json"
            normalized.write_text(
                json.dumps([{"source_url": profile_url}, {"source_url": "https://www.linkedin.com/in/other"}]),
                encoding="utf-8",
            )
            raw_with_person = run_dir / "pdl.raw.json"
            raw_with_person.write_text(json.dumps({"data": [{"linkedin_url": "linkedin.com/in/example"}]}), encoding="utf-8")
            raw_with_similar = run_dir / "apify.raw.json"
            raw_with_similar.write_text(json.dumps([{"linkedinUrl": "https://www.linkedin.com/in/example2"}]), encoding="utf-8")

            with patch.object(privacy, "OUTPUT_DIR", output_dir):
                privacy.remove_candidate_artifacts(profile_url)

            self.assertFalse(raw_with_person.exists())
            self.assertTrue(raw_with_similar.exists())
            self.assertEqual(
                json.loads(normalized.read_text(encoding="utf-8")),
                [{"source_url": "https://www.linkedin.com/in/other"}],
            )


if __name__ == "__main__":
    unittest.main()

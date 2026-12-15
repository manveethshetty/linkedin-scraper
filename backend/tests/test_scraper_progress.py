import csv
import json
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import MagicMock, patch

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT))

import search


class ScraperProgressTests(unittest.TestCase):
    def test_experience_entry_keeps_role_dates_and_company(self):
        entry = search.parse_experience_entry(
            "Data Analyst\nDemo Company · Full-time\nJan 2020 - Jan 2024\nBuilt dashboards."
        )
        self.assertEqual(entry["role"], "Data Analyst")
        self.assertEqual(entry["company"], "Demo Company")
        self.assertEqual(entry["start_date"], "2020-01")
        self.assertEqual(entry["end_date"], "2024-01")
        self.assertEqual(entry["description"], "Built dashboards.")

    def test_grouped_experience_uses_parent_company(self):
        entry = search.parse_experience_entry(
            "Senior Data Analyst\nJan 2022 - Jan 2024\nLed dashboards.",
            parent_company="Demo Company",
        )
        self.assertEqual(entry["role"], "Senior Data Analyst")
        self.assertEqual(entry["company"], "Demo Company")
        self.assertEqual(entry["start_date"], "2022-01")
        self.assertEqual(entry["end_date"], "2024-01")

    def test_saves_candidate_outputs_and_progress_incrementally(self):
        candidate = {
            "name": "Example Candidate",
            "url": "https://www.linkedin.com/in/example",
            "source_url": "https://www.linkedin.com/in/example",
            "headline": "Data Analyst",
            "work_location": "Mangaluru",
            "current_company": "Example Co",
            "current_role": "Senior Analyst",
            "total_experience_years": 3,
            "skills": ["Python", "SQL"],
            "employment_history": [
                {
                    "company": "Example Co",
                    "role": "Analyst",
                    "start_date": "2021-01",
                    "end_date": "2023-01",
                    "duration": "2 years",
                    "description": None,
                },
                {
                    "company": "Example Co",
                    "role": "Senior Analyst",
                    "start_date": "2023-01",
                    "end_date": None,
                    "duration": "1 year",
                    "description": None,
                },
            ],
        }
        criteria = {
            "technical_role": "Data Analyst",
            "minimum_experience": 2,
            "work_location": "Mangaluru",
        }

        with tempfile.TemporaryDirectory() as directory:
            with patch.object(search, "OUTPUT_DIR", Path(directory)):
                paths = search.output_paths(criteria)
                progress = {
                    "date": date.today().isoformat(),
                    "criteria": criteria,
                    "attempted_urls": [candidate["url"]],
                    "completed_urls": [candidate["url"]],
                    "candidates": [candidate],
                }
                daily_state = {
                    "date": date.today().isoformat(),
                    "visited_urls": [candidate["url"]],
                }

                search.save_progress(progress, daily_state, paths)

                output = json.loads(paths["json"].read_text(encoding="utf-8"))
                checkpoint = json.loads(
                    paths["progress"].read_text(encoding="utf-8")
                )
                self.assertEqual(len(output["all"]), 1)
                self.assertEqual(len(output["matches"]), 1)
                self.assertEqual(checkpoint["completed_urls"], [candidate["url"]])
                self.assertTrue(paths["all_csv"].exists())
                self.assertTrue(paths["matches_csv"].exists())
                with paths["daily_csv"].open(encoding="utf-8") as csv_file:
                    header = csv_file.readline().strip().split(",")
                self.assertEqual(
                    header,
                    [
                        "Name",
                        "Headline",
                        "Location",
                        "Profile_URL",
                        "About",
                        "Current_Company",
                        "Current_Role",
                        "Full_Experience_Chain",
                        "All_Skills",
                    ],
                )
                with paths["daily_csv"].open(
                    newline="", encoding="utf-8"
                ) as csv_file:
                    row = next(csv.DictReader(csv_file))
                experience_chain = json.loads(row["Full_Experience_Chain"])
                self.assertEqual(
                    [role["role"] for role in experience_chain],
                    ["Analyst", "Senior Analyst"],
                )
                self.assertEqual(row["All_Skills"], "Python; SQL")
                search.save_progress(progress, daily_state, paths)
                self.assertEqual(
                    len(paths["daily_csv"].read_text(encoding="utf-8").splitlines()),
                    2,
                )

    def test_daily_cap_prevents_further_page_interaction(self):
        criteria = {
            "technical_role": "Data Analyst",
            "minimum_experience": 2,
            "work_location": "Mangaluru",
        }
        saved_candidate = {"name": "Previously saved"}
        progress = {"candidates": [saved_candidate]}
        daily_state = {
            "date": date.today().isoformat(),
            "visited_urls": [f"https://www.linkedin.com/in/{index}" for index in range(50)],
        }

        result = search.search_candidates(
            page=object(),
            criteria=criteria,
            progress=progress,
            daily_state=daily_state,
            paths={},
        )

        self.assertEqual(result, [saved_candidate])

    def test_database_known_profiles_are_skipped_before_profile_fetch(self):
        class FakePage:
            url = ""

            def goto(self, url, **kwargs):
                self.url = url

            def bring_to_front(self):
                return None

        page = FakePage()
        person = {
            "name": "Already stored",
            "url": "https://www.linkedin.com/in/already-stored",
        }
        progress = {
            "candidates": [],
            "attempted_urls": [],
            "completed_urls": [],
        }
        daily_state = {"visited_urls": []}
        criteria = {
            "technical_role": "Data Analyst",
            "minimum_experience": 2,
            "work_location": "Mangaluru",
        }

        with patch.object(search, "apply_location_filter"), patch.object(
            search, "scrape_result_cards", side_effect=[[person], []]
        ), patch.object(search, "collect_profile") as collect_profile:
            result = search.search_candidates(
                page,
                criteria,
                progress,
                daily_state,
                {},
                ["https://linkedin.com/in/already-stored/"],
            )

        self.assertEqual(result, [])
        self.assertEqual(
            progress["known_profile_urls"],
            ["https://www.linkedin.com/in/already-stored"],
        )
        collect_profile.assert_not_called()

    def test_cooldown_only_between_profile_visits(self):
        class FakePage:
            url = ""

            def goto(self, url, **kwargs):
                self.url = url

            def bring_to_front(self):
                return None

        people = [
            {"name": f"Person {index}", "url": f"https://www.linkedin.com/in/person-{index}"}
            for index in range(2)
        ]
        progress = {"candidates": [], "attempted_urls": [], "completed_urls": []}
        daily_state = {"visited_urls": []}
        criteria = {
            "technical_role": "Data Analyst",
            "minimum_experience": 2,
            "work_location": "Mangaluru",
        }

        with patch.object(search, "apply_location_filter"), patch.object(
            search, "scrape_result_cards", side_effect=[people, []]
        ), patch.object(
            search, "collect_profile",
            side_effect=lambda page, person: {**person, "total_experience_years": 3},
        ) as collect_profile, patch.object(
            search, "profile_cooldown_seconds", return_value=10.5
        ), patch.object(search.time, "sleep") as sleep, patch.object(
            search, "atomic_write_json"
        ), patch.object(search, "save_progress"):
            search.search_candidates(
                FakePage(), criteria, progress, daily_state, {"daily": None, "progress": None}
            )

        self.assertEqual(collect_profile.call_count, 2)
        self.assertEqual([call.args[0] for call in sleep.call_args_list], [8.5, 2])
        self.assertEqual(len(daily_state["visited_urls"]), 2)

    def test_about_see_more_click_waits(self):
        page = MagicMock()
        button = page.locator.return_value.filter.return_value.first
        button.count.return_value = 1

        with patch.object(search, "pause_for_detail_action") as pause:
            search.expand_about(page)

        self.assertIn("section:has(#about)", page.locator.call_args.args[0])
        button.click.assert_called_once_with()
        pause.assert_called_once_with()

    def test_detail_page_waits_before_navigation(self):
        page = MagicMock()
        url = "https://www.linkedin.com/in/example/details/experience/"
        events = []
        page.goto.side_effect = lambda *args, **kwargs: events.append("goto")

        with patch.object(
            search, "pause_for_detail_action", side_effect=lambda: events.append("pause")
        ):
            search.open_detail_page(page, url)

        self.assertEqual(events, ["pause", "goto"])
        page.goto.assert_called_once_with(
            url, wait_until="domcontentloaded", timeout=30000
        )

    def test_mid_run_break_happens_once_before_profile_25(self):
        class FakePage:
            url = ""

            def goto(self, url, **kwargs):
                self.url = url

            def bring_to_front(self):
                return None

        person = {"name": "Person 25", "url": "https://www.linkedin.com/in/person-25"}
        progress = {"candidates": [], "attempted_urls": [], "completed_urls": []}
        daily_state = {
            "visited_urls": [
                f"https://www.linkedin.com/in/person-{index}"
                for index in range(1, 25)
            ],
            "mid_run_break_taken": False,
        }
        criteria = {
            "technical_role": "Data Analyst",
            "minimum_experience": 2,
            "work_location": "Mangaluru",
        }

        with patch.object(search, "apply_location_filter"), patch.object(
            search, "scrape_result_cards", side_effect=[[person], []]
        ), patch.object(
            search, "collect_profile",
            return_value={**person, "total_experience_years": 3},
        ), patch.object(search.random, "uniform", return_value=45), patch.object(
            search.time, "sleep"
        ) as sleep, patch.object(search, "atomic_write_json"), patch.object(
            search, "save_progress"
        ):
            search.search_candidates(
                FakePage(), criteria, progress, daily_state, {"daily": None, "progress": None}
            )

        sleep.assert_called_once_with(45)
        self.assertTrue(daily_state["mid_run_break_taken"])
        self.assertEqual(len(daily_state["visited_urls"]), 25)

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "daily.json"
            path.write_text(
                json.dumps({"date": date.today().isoformat(), **daily_state}),
                encoding="utf-8",
            )
            self.assertTrue(search.load_daily_state(path)["mid_run_break_taken"])


    # --- helpers for the profile-loop tests below ---
    class LoopPage:
        url = ""

        def goto(self, url, **kwargs):
            self.url = url

        def bring_to_front(self):
            return None

        def is_closed(self):
            return False

    def run_profile_loop(self, people, collect, blocked_hashes=None):
        progress = {"candidates": [], "attempted_urls": [], "completed_urls": []}
        daily_state = {"visited_urls": []}
        criteria = {
            "technical_role": "Data Analyst",
            "minimum_experience": 2,
            "work_location": "Mangaluru",
        }
        with patch.object(search, "apply_location_filter"), patch.object(
            search, "scrape_result_cards", side_effect=[people, []]
        ), patch.object(
            search, "collect_profile", side_effect=collect
        ) as collect_profile, patch.object(search.time, "sleep"), patch.object(
            search, "atomic_write_json"
        ), patch.object(search, "save_progress"):
            search.search_candidates(
                self.LoopPage(),
                criteria,
                progress,
                daily_state,
                {"daily": None, "progress": None},
                blocked_profile_hashes=blocked_hashes,
            )
        return collect_profile, progress

    def people(self, count):
        return [
            {"name": f"Person {index}", "url": f"https://www.linkedin.com/in/person-{index}"}
            for index in range(count)
        ]

    def test_phone_verification_stops_the_whole_run(self):
        calls = []

        def collect(page, person):
            calls.append(person["url"])
            raise search.VerificationRequired("phone", "phone check")

        with self.assertRaises(search.VerificationRequired):
            self.run_profile_loop(self.people(3), collect)
        self.assertEqual(len(calls), 1)

    def test_one_failed_profile_does_not_end_the_run(self):
        outcomes = iter([search.PlaywrightError("Timeout 15000ms exceeded"), None])

        def collect(page, person):
            error = next(outcomes)
            if error:
                raise error
            return {**person, "total_experience_years": 3}

        collect_profile, progress = self.run_profile_loop(self.people(2), collect)
        self.assertEqual(collect_profile.call_count, 2)
        self.assertEqual(len(progress["completed_urls"]), 1)

    def test_repeated_profile_failures_stop_the_run(self):
        def collect(page, person):
            raise search.PlaywrightError("Timeout 15000ms exceeded")

        with self.assertRaises(RuntimeError) as raised:
            self.run_profile_loop(self.people(5), collect)
        self.assertIn("3 profiles in a row", str(raised.exception))

    def test_deleted_profiles_are_never_visited(self):
        people = self.people(2)
        blocked = {search.profile_url_hash(people[0]["url"] + "/")}
        collect_profile, _ = self.run_profile_loop(
            people,
            lambda page, person: {**person, "total_experience_years": 3},
            blocked_hashes=blocked,
        )
        visited = [call.args[1]["url"] for call in collect_profile.call_args_list]
        self.assertEqual(visited, [people[1]["url"]])

    def test_backend_and_scraper_hash_profile_urls_the_same_way(self):
        backend_root = str(PROJECT_ROOT / "backend")
        if backend_root not in sys.path:
            sys.path.insert(0, backend_root)
        from app.services.search import profile_url_hash

        url = "https://linkedin.com/in/Asha-Shetty/?trk=search"
        self.assertEqual(search.profile_url_hash(url), profile_url_hash(url))

    def test_changing_minimum_experience_keeps_progress(self):
        criteria = {
            "technical_role": "Data Analyst",
            "minimum_experience": 2,
            "work_location": "Mangaluru",
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "progress.json"
            path.write_text(
                json.dumps(
                    {
                        "date": date.today().isoformat(),
                        "criteria": criteria,
                        "attempted_urls": ["a"],
                        "completed_urls": ["a"],
                        "candidates": [{"url": "a"}],
                    }
                ),
                encoding="utf-8",
            )
            loaded = search.load_progress(path, {**criteria, "minimum_experience": 5})
            self.assertEqual(loaded["completed_urls"], ["a"])
            self.assertEqual(loaded["criteria"]["minimum_experience"], 5)
            other_role = search.load_progress(
                path, {**criteria, "technical_role": "Data Engineer"}
            )
            self.assertEqual(other_role["completed_urls"], [])

    def test_experience_items_keep_positions_with_nested_descriptions(self):
        # Shape of LIST_ITEMS_SCRIPT output for a real LinkedIn page: a single
        # position whose description sits in a nested <li>, then a company
        # group with two roles.
        items = [
            {"lines": ["Data Analyst", "Acme · Full-time", "Mar 2023 - Present · 1 yr", "Mangaluru"], "parent": None},
            {"lines": ["Built dashboards for sales in 2019 - 2020 data."], "parent": 0},
            {"lines": ["Skills: SQL · Python"], "parent": 0},
            {"lines": ["Globex", "Full-time · 4 yrs"], "parent": None},
            {"lines": ["Senior Analyst", "Jan 2021 - Feb 2023 · 2 yrs 2 mos"], "parent": 3},
            {"lines": ["Analyst", "Jan 2019 - Dec 2020 · 2 yrs"], "parent": 3},
            {"lines": ["Owned weekly reporting."], "parent": 5},
        ]
        entries = search.experience_entries_from_items(items)
        self.assertEqual(
            [(e["role"], e["company"], e["start_date"]) for e in entries],
            [
                ("Data Analyst", "Acme", "2023-03"),
                ("Senior Analyst", "Globex", "2021-01"),
                ("Analyst", "Globex", "2019-01"),
            ],
        )
        self.assertIn("Skills: SQL", entries[0]["description"])
        self.assertIn("Owned weekly reporting.", entries[2]["description"])

    def test_skills_take_top_level_items_only(self):
        items = [
            {"lines": ["Python"], "parent": None},
            {"lines": ["Endorsed by 3 colleagues"], "parent": 0},
            {"lines": ["SQL"], "parent": None},
            {"lines": ["12 endorsements"], "parent": None},
            {"lines": ["Python"], "parent": None},
        ]
        self.assertEqual(search.skills_from_items(items), ["Python", "SQL"])

    def test_list_items_script_on_linkedin_like_markup(self):
        try:
            from playwright.sync_api import sync_playwright

            playwright = sync_playwright().start()
            browser = playwright.chromium.launch()
        except Exception as error:  # Browser not installed on this machine.
            self.skipTest(f"Chromium unavailable: {error}")
        try:
            page = browser.new_page()
            page.set_content(
                """<main><ul>
                <li><div><span aria-hidden="true">Data Analyst</span>
                  <span class="visually-hidden">Data Analyst</span>
                  <span aria-hidden="true">Acme · Full-time</span>
                  <span aria-hidden="true">Mar 2023 - Present · 1 yr</span></div>
                  <ul><li><span aria-hidden="true">Built dashboards.</span></li></ul>
                </li>
                <li><span aria-hidden="true">Globex</span>
                  <ul><li><span aria-hidden="true">Analyst</span>
                    <span aria-hidden="true">Jan 2019 - Dec 2020</span></li></ul>
                </li></ul></main>"""
            )
            entries = search.experience_entries_from_items(search.list_items(page))
        finally:
            browser.close()
            playwright.stop()
        self.assertEqual(
            [(e["role"], e["company"], e["description"]) for e in entries],
            [("Data Analyst", "Acme", "Built dashboards."), ("Analyst", "Globex", None)],
        )

    def test_scraper_lock_allows_one_holder(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(search, "OUTPUT_DIR", Path(directory)):
                with search.scraper_lock() as first:
                    with search.scraper_lock() as second:
                        self.assertTrue(first)
                        self.assertFalse(second)
                with search.scraper_lock() as again:
                    self.assertTrue(again)

    def test_challenge_text_on_profiles_is_ignored(self):
        import login

        class TextPage:
            def __init__(self, url, text):
                self.url = url
                self.text = text

            def locator(self, selector):
                page = self

                class Locator:
                    def inner_text(self, timeout=None):
                        return page.text

                    def count(self):
                        return 0

                return Locator()

        about = "I build captcha solvers. Please verify your phone number with HR."
        profile = TextPage("https://www.linkedin.com/in/someone/", about)
        self.assertFalse(login.is_captcha(profile))
        self.assertFalse(login.is_phone_verification(profile))
        checkpoint = TextPage("https://www.linkedin.com/checkpoint/challenge/x", about)
        self.assertTrue(login.is_captcha(checkpoint))
        self.assertTrue(login.is_phone_verification(checkpoint))


if __name__ == "__main__":
    unittest.main()

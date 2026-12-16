import csv
import json
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import MagicMock, patch

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT / "scraper"))

import search


class ScraperProgressTests(unittest.TestCase):
    def setUp(self):
        # login.py loads the project .env; tests must not depend on its values.
        environment = patch.dict(
            search.os.environ,
            {"SCRAPER_SAVE_HTML": "", "MAX_PROFILES_PER_RUN": "", "MAX_RESULT_PAGES": ""},
        )
        environment.start()
        self.addCleanup(environment.stop)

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
        ), patch.object(search, "pause_between_result_pages"), patch.object(
            search.time, "sleep"
        ) as sleep, patch.object(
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
            url, wait_until="domcontentloaded", timeout=45000
        )

    def test_missing_optional_detail_pages_keep_profile(self):
        page = MagicMock()
        person = {"name": "Asha", "url": "https://www.linkedin.com/in/asha"}

        def missing_detail(page, url):
            page.url = url
            return MagicMock(status=404)

        with patch.object(search, "open_page"), patch.object(
            search, "handle_challenges", side_effect=lambda page: page
        ), patch.object(search, "load_lazy_sections"), patch.object(
            search, "expand_about"
        ), patch.object(search, "save_debug_html"), patch.object(
            search, "profile_fields", return_value={
                "name": "Asha", "headline": None, "location": "Udupi",
                "about": None, "current_company": None,
            }
        ), patch.object(search, "profile_skills", return_value=[]), patch.object(
            search, "open_detail_page", side_effect=missing_detail
        ):
            candidate = search.collect_profile(page, person)

        self.assertEqual(candidate["source_url"], person["url"])
        self.assertIsNone(candidate["about"])
        self.assertIsNone(candidate["current_company"])
        self.assertIsNone(candidate["total_experience_years"])
        self.assertEqual(candidate["employment_history"], [])
        self.assertEqual(candidate["skills"], [])

    def test_slow_page_load_is_retried_once(self):
        page = MagicMock()
        page.goto.side_effect = [search.PlaywrightTimeoutError("slow"), None]
        with patch.object(search.time, "sleep"):
            search.open_page(page, "https://www.linkedin.com/in/example/")
        self.assertEqual(page.goto.call_count, 2)
        page.goto.side_effect = search.PlaywrightTimeoutError("still slow")
        with patch.object(search.time, "sleep"), self.assertRaises(search.PlaywrightTimeoutError):
            search.open_page(page, "https://www.linkedin.com/in/example/")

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
            search, "pause_between_result_pages"
        ), patch.object(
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

    def run_capped(self, pages, cap, work_location="Mangaluru", known=None):
        progress = {"candidates": [], "attempted_urls": [], "completed_urls": []}
        daily_state = {"visited_urls": []}
        criteria = {
            "technical_role": "Data Analyst",
            "minimum_experience": 2,
            "work_location": work_location,
        }
        with patch.dict(search.os.environ, {"MAX_PROFILES_PER_RUN": str(cap)}), patch.object(
            search, "apply_location_filter"
        ), patch.object(
            search, "scrape_result_cards", side_effect=pages
        ) as cards, patch.object(
            search, "collect_profile",
            side_effect=lambda page, person: {**person, "total_experience_years": 3},
        ) as collect_profile, patch.object(search.time, "sleep"), patch.object(
            search, "atomic_write_json"
        ), patch.object(search, "save_progress"):
            search.search_candidates(
                self.LoopPage(), criteria, progress, daily_state,
                {"daily": None, "progress": None}, known,
            )
        visited = [call.args[1]["url"] for call in collect_profile.call_args_list]
        return visited, cards, progress, daily_state

    def test_max_profiles_per_run_caps_visits(self):
        people = self.people(8)
        known = people[7]["url"]
        visited, cards, progress, daily_state = self.run_capped(
            [people], cap=5, known=[known]
        )
        self.assertEqual(visited, [person["url"] for person in people[:5]])
        self.assertEqual(len(daily_state["visited_urls"]), 5)
        # Stored profiles after the cap are still reported for scoring.
        self.assertEqual(progress["known_profile_urls"], [known])
        # Enough new profiles on page 1: no second results page.
        self.assertEqual(cards.call_count, 1)

    def test_pages_further_only_while_short_of_new_profiles(self):
        people = self.people(7)
        visited, cards, _, _ = self.run_capped([people[:3], people[3:], []], cap=5)
        self.assertEqual(cards.call_count, 2)
        self.assertEqual(len(visited), 5)

    def test_capped_run_for_both_locations_alternates(self):
        mangaluru = self.people(4)
        udupi = [
            {"name": f"U {index}", "url": f"https://www.linkedin.com/in/udupi-{index}"}
            for index in range(4)
        ]
        visited, cards, _, _ = self.run_capped(
            [mangaluru, udupi], cap=4, work_location="Both"
        )
        self.assertEqual(cards.call_count, 2)
        self.assertEqual(
            visited,
            [mangaluru[0]["url"], udupi[0]["url"], mangaluru[1]["url"], udupi[1]["url"]],
        )

    def run_paging(self, pages, cap, next_page=None, completed=()):
        """One capped Mangaluru run; returns (result pages requested, visited URLs, progress)."""
        progress = {
            "candidates": [], "attempted_urls": [], "completed_urls": list(completed),
            "next_page": dict(next_page or {}),
        }
        page = self.LoopPage()
        requested = []

        def goto(url, **kwargs):
            requested.append(url)
            page.url = url

        page.goto = goto
        filtered = "https://www.linkedin.com/search/results/people/?keywords=x&geoUrn=1"

        def filter_location(fake_page, location):
            fake_page.url = filtered

        with patch.dict(search.os.environ, {"MAX_PROFILES_PER_RUN": str(cap)}), patch.object(
            search, "apply_location_filter", side_effect=filter_location
        ), patch.object(search, "scrape_result_cards", side_effect=pages), patch.object(
            search, "collect_profile",
            side_effect=lambda fake_page, person: {**person, "total_experience_years": 3},
        ) as collect_profile, patch.object(search.time, "sleep"), patch.object(
            search, "atomic_write_json"
        ), patch.object(search, "save_progress"):
            search.search_candidates(
                page,
                {"technical_role": "Data Analyst", "minimum_experience": 2,
                 "work_location": "Mangaluru"},
                progress, {"visited_urls": []}, {"daily": None, "progress": None},
            )
        result_pages = [
            dict(search.parse_qsl(search.urlsplit(url).query)).get("page", "1")
            for url in requested[1:]  # requested[0] is the unfiltered search
        ]
        visited = [call.args[1]["url"] for call in collect_profile.call_args_list]
        return result_pages, visited, progress

    def test_paging_resumes_where_the_last_run_stopped(self):
        people = self.people(30)
        # The run needs 15 new people: page 1 has 10, page 2 the next 10.
        pages, visited, progress = self.run_paging([people[:10], people[10:20]], cap=15)
        self.assertEqual(pages, ["2"])  # page 1 is the filtered URL itself
        self.assertEqual(len(visited), 15)
        self.assertEqual(progress["next_page"], {"Mangaluru": 2})

        pages, _, progress = self.run_paging(
            [people[20:30]], cap=5, next_page=progress["next_page"]
        )
        self.assertEqual(pages, ["2"])  # starts on page 2, not page 1
        self.assertEqual(progress["next_page"], {"Mangaluru": 2})

    def test_paging_restarts_at_the_top_after_the_last_result(self):
        _, _, progress = self.run_paging(
            [self.people(3), []], cap=5, next_page={"Mangaluru": 7}
        )
        self.assertEqual(progress["next_page"], {"Mangaluru": 1})

    def test_pages_past_already_stored_profiles(self):
        stored = self.people(10)
        new = [
            {"name": f"New {index}", "url": f"https://www.linkedin.com/in/new-{index}"}
            for index in range(10)
        ]
        pages, visited, progress = self.run_paging(
            [stored, new], cap=5, completed=[person["url"] for person in stored]
        )
        self.assertEqual(pages, ["2"])
        self.assertEqual(visited, [person["url"] for person in new[:5]])
        self.assertEqual(progress["next_page"], {"Mangaluru": 2})

    def test_max_result_pages_is_clamped_to_linkedin_limit(self):
        for raw, expected in (("", 100), ("x", 100), ("10", 10), ("0", 1), ("500", 100)):
            with patch.dict(search.os.environ, {"MAX_RESULT_PAGES": raw}):
                self.assertEqual(search.max_result_pages(), expected)

    def test_saved_next_page_survives_reload(self):
        criteria = {"technical_role": "Data Analyst", "minimum_experience": 2,
                    "work_location": "Mangaluru"}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "progress.json"
            path.write_text(json.dumps({
                "date": "2000-01-01", "criteria": criteria, "candidates": [],
                "completed_urls": [], "attempted_urls": [], "known_profile_urls": [],
                "next_page": {"Mangaluru": 4, "Udupi": "bad"},
            }), encoding="utf-8")
            self.assertEqual(
                search.load_progress(path, criteria)["next_page"], {"Mangaluru": 4}
            )

    def test_max_profiles_per_run_defaults_to_daily_limit(self):
        for raw, expected in (("", 50), ("abc", 50), ("5", 5), ("0", 1), ("500", 50)):
            with patch.dict(search.os.environ, {"MAX_PROFILES_PER_RUN": raw}):
                self.assertEqual(search.max_profiles_per_run(), expected)

    def test_debug_html_saved_only_when_enabled(self):
        page = MagicMock()
        page.content.return_value = "<html><main>profile</main></html>"
        url = "https://www.linkedin.com/in/example"
        with tempfile.TemporaryDirectory() as directory, patch.object(
            search, "OUTPUT_DIR", Path(directory)
        ):
            with patch.dict(search.os.environ, {"SCRAPER_SAVE_HTML": ""}):
                search.save_debug_html(page, url, "profile")
            folder = Path(directory) / "debug-html" / search.profile_url_hash(url)
            self.assertFalse(folder.exists())

            with patch.dict(search.os.environ, {"SCRAPER_SAVE_HTML": "1"}):
                search.save_debug_html(page, url, "profile")
            self.assertEqual(
                (folder / "profile.html").read_text(encoding="utf-8"),
                "<html><main>profile</main></html>",
            )
            self.assertEqual([path.name for path in folder.iterdir()], ["profile.html"])

    def test_backend_and_scraper_hash_profile_urls_the_same_way(self):
        backend_root = str(PROJECT_ROOT / "backend")
        if backend_root not in sys.path:
            sys.path.insert(0, backend_root)
        from app.services.search import profile_url_hash

        url = "https://linkedin.com/in/Asha-Shetty/?trk=search"
        self.assertEqual(search.profile_url_hash(url), profile_url_hash(url))

    def test_backend_recognises_the_scraper_captcha_line(self):
        backend_root = str(PROJECT_ROOT / "backend")
        if backend_root not in sys.path:
            sys.path.insert(0, backend_root)
        import login
        from app.services import runs

        self.assertEqual(runs.CAPTCHA_WAITING_MESSAGE, login.CAPTCHA_WAITING_MESSAGE)
        self.assertEqual(runs.CAPTCHA_WAIT_MINUTES, login.CAPTCHA_WAIT_MINUTES)
        self.assertEqual(login.CAPTCHA_WAIT_MINUTES, 5)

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

    def _cards_from_markup(self, markup):
        try:
            from playwright.sync_api import sync_playwright

            playwright = sync_playwright().start()
            browser = playwright.chromium.launch()
        except Exception as error:  # Browser not installed on this machine.
            self.skipTest(f"Chromium unavailable: {error}")
        try:
            page = browser.new_page()
            page.set_content(markup)
            return search.read_result_cards(page)
        finally:
            browser.close()
            playwright.stop()

    def test_result_cards_without_entity_classes(self):
        found = self._cards_from_markup(
            """<ul>
            <li role="listitem"><div>
              <a href="https://www.linkedin.com/in/asha-shetty?miniProfileUrn=x"
                 aria-label="View Asha Shetty’s profile"><img alt="Asha Shetty"></a>
              <div><a href="https://www.linkedin.com/in/asha-shetty?miniProfileUrn=x">
                <span aria-hidden="true">Asha Shetty</span></a>
                <span> • 2nd</span></div>
              <div>AI Engineer at Acme</div>
              <div>Mangaluru, Karnataka, India</div>
              <p>Current: ML Engineer at Acme</p>
              <button>Connect</button>
            </div></li>
            <li role="listitem"><div>
              <a href="https://www.linkedin.com/in/ravi-k/"><div>Ravi K</div></a>
              <div>Data Scientist</div><div>Udupi</div>
            </div></li>
            <li role="listitem"><a href="/jobs/">Jobs</a></li>
            </ul>"""
        )
        self.assertEqual((found["items"], found["with_link"]), (3, 2))
        self.assertEqual(
            [(p["name"], p["headline"], p["location"], p["url"]) for p in found["people"]],
            [
                ("Asha Shetty", "AI Engineer at Acme", "Mangaluru, Karnataka, India",
                 "https://www.linkedin.com/in/asha-shetty"),
                ("Ravi K", "Data Scientist", "Udupi", "https://www.linkedin.com/in/ravi-k"),
            ],
        )
        self.assertEqual(found["people"][0]["current"], "Current: ML Engineer at Acme")

    def test_result_cards_keep_the_demo_markup(self):
        found = self._cards_from_markup(
            """<ul><li role="listitem"><a href="https://www.linkedin.com/in/demo-1">
              <div class="entity-result__title-text">Demo Person</div></a>
              <div class="entity-result__primary-subtitle">Data Analyst</div>
              <div class="entity-result__secondary-subtitle">Udupi</div>
              <div class="entity-result__simple-insight-text">Demo Company</div>
            </li></ul>"""
        )
        self.assertEqual(
            found["people"][0],
            {"name": "Demo Person", "headline": "Data Analyst", "location": "Udupi",
             "current": "Demo Company", "url": "https://www.linkedin.com/in/demo-1",
             "source_url": "https://www.linkedin.com/in/demo-1"},
        )

    def test_unreadable_result_cards_stop_the_run(self):
        page = MagicMock()
        with patch.object(
            search, "read_result_cards",
            return_value={"items": 10, "with_link": 10, "people": []},
        ):
            with self.assertRaises(search.ResultsNotRecognised):
                search.scrape_result_cards(page)
        with patch.object(
            search, "read_result_cards",
            return_value={"items": 2, "with_link": 0, "people": []},
        ):
            self.assertEqual(search.scrape_result_cards(page), [])

    def _page_with(self, markup, read):
        try:
            from playwright.sync_api import sync_playwright

            playwright = sync_playwright().start()
            browser = playwright.chromium.launch()
        except Exception as error:  # Browser not installed on this machine.
            self.skipTest(f"Chromium unavailable: {error}")
        try:
            page = browser.new_page()
            page.set_content(markup)
            return read(page)
        finally:
            browser.close()
            playwright.stop()

    def test_2026_experience_entries(self):
        def item(key, *lines, inner=""):
            body = "".join(f"<p>{line}</p>" for line in lines)
            return f'<div componentkey="entity-collection-item--{key}"><div>{body}</div>{inner}</div>'

        markup = "<main><section>" + "".join([
            item("a", "Data Analyst", "Qualcomm · Full-time", "May 2025 - Present · 1 yr 8 mos",
                 "Present", "Bengaluru, Karnataka, India · On-site", "Built reports."),
            item("b", "Associate", "· Full-time", "Jan 2024 - Apr 2025 · 1 yr 4 mos", "Remote",
                 "certificate.pdf"),
            item("c", "Globex", "3 yrs", inner=(
                item("c1", "Senior Analyst", "Jan 2022 - Dec 2023 · 2 yrs", "Led dashboards.")
                + item("c2", "Analyst", "Jan 2021 - Dec 2021 · 1 yr")
            )),
        ]) + "</section></main>"
        entries = self._page_with(
            markup, lambda page: search.experience_entries_from_items(search.list_items(page))
        )
        self.assertEqual(
            [(e["role"], e["company"], e["start_date"], e["location"], e["description"])
             for e in entries],
            [
                ("Data Analyst", "Qualcomm", "2025-05", "Bengaluru, Karnataka, India · On-site",
                 "Built reports."),
                ("Associate", None, "2024-01", "Remote", None),
                ("Senior Analyst", "Globex", "2022-01", None, "Led dashboards."),
                ("Analyst", "Globex", "2021-01", None, None),
            ],
        )

    FOOTER = ("<div><p>About</p><p>Accessibility</p><p>Talent Solutions</p>"
              "<p>Deutsch (German)</p></div>")

    def test_2026_skills_page_without_readable_entries(self):
        markup = ("<main><section><p>Skills</p><p>All</p><p>Industry Knowledge</p>"
                  "<p>Tools &amp; Technologies</p><div><p>Python (Programming Language)</p>"
                  "<p>Data Analyst at Acme</p><p>3 endorsements</p></div>"
                  "<div><p>Power BI</p><p>Endorsed by Asha Shetty</p></div></section>"
                  "<p>More profiles for you</p><p>Ravi Kumar</p><p>· 3rd+</p><p>Connect</p>"
                  + self.FOOTER + "</main>")
        history = [{"description": "Built reports.\nSentiment Analysis, SQL and +4 skills"},
                   {"description": "Skills: Machine Learning · Power BI"},
                   {"description": "Skills: Python (Programming Language), Data Lakes, +5 skills"}]
        skills = self._page_with(
            markup, lambda page: search.read_skills(page, history, ["Excel"])
        )
        self.assertEqual(skills, ["Python (Programming Language)", "Power BI", "Excel",
                                  "Sentiment Analysis", "SQL", "Machine Learning",
                                  "Data Lakes"])

    def test_2026_profile_skills_card(self):
        markup = ("<main><section><p>Skills (17)</p><p>LLMOps</p>"
                  "<p>3 experiences at Updapt and 2 other companies</p><p>1 endorsement</p>"
                  "<p>Data Analytics</p><p>AI Engineer at Updapt</p><p>Show all</p></section>"
                  "<section><p>Interests</p><p>Top Voices</p></section>" + self.FOOTER + "</main>")
        self.assertEqual(self._page_with(markup, search.profile_skills), ["LLMOps", "Data Analytics"])

    def test_2026_company_with_several_roles(self):
        def role(title, dates, *rest):
            return "<li>" + "".join(f"<p>{line}</p>" for line in (title, dates, *rest)) + "</li>"
        markup = (
            '<main><div componentkey="entity-collection-item-1"><div><p>Altimetrik</p>'
            "<p>Full-time · 1 yr 2 mos</p><p>Bengaluru, Karnataka, India</p></div><ul>"
            + role("Associate Engineer - AI", "Nov 2025 - Present · 2 mos", "Hybrid", "Present",
                   "Skills: Python (Programming Language), Data Lakes, +5 skills")
            + role("Software Trainee", "May 2025 - Oct 2025 · 6 mos", "On-site")
            + '</ul></div><div componentkey="entity-collection-item-2"><div><p>Intern</p>'
            "<p>Acme · Internship</p><p>Jan 2024 - Apr 2024 · 4 mos</p></div></div>"
            '<nav><ul><li>All</li></ul></nav></main>'
        )
        entries = self._page_with(
            markup, lambda page: search.experience_entries_from_items(search.list_items(page))
        )
        self.assertEqual(
            [(e["role"], e["company"], e["start_date"], e["end_date"] is not None, e["location"])
             for e in entries],
            [("Associate Engineer - AI", "Altimetrik", "2025-11", True, "Hybrid"),
             ("Software Trainee", "Altimetrik", "2025-05", True, "On-site"),
             ("Intern", "Acme", "2024-01", True, None)],
        )

    def test_wait_for_entries_ignores_the_tab_list(self):
        tabs_only = '<main><nav><ul><li>All</li><li>Other Skills</li></ul></nav></main>'
        with_entry = tabs_only.replace(
            "</nav>", '</nav><div componentkey="entity-collection-item-9">SQL</div>'
        )
        self.assertFalse(self._page_with(tabs_only, lambda page: search.wait_for_entries(page, 300)))
        self.assertTrue(self._page_with(with_entry, lambda page: search.wait_for_entries(page, 300)))

    def test_2026_about_card_and_footer(self):
        markup = ("<main><section><div><h2>Asha Shetty</h2><p>Analyst</p>"
                  "<p>Udupi, Karnataka, India</p><p>Contact info</p></div></section>"
                  "<section><div><p>About</p></div><div><p>I clean data.</p>"
                  "<button>…see more</button></div></section>" + self.FOOTER + "</main>")
        self.assertEqual(self._page_with(markup, search.profile_fields)["about"], "I clean data.")
        no_about = markup.replace("<p>About</p>", "<p>Activity</p>")
        self.assertIsNone(self._page_with(no_about, search.profile_fields)["about"])

    def test_load_lazy_sections_stops_when_the_page_stops_growing(self):
        page = MagicMock()
        page.viewport_size = {"width": 1280, "height": 800}
        page.evaluate.side_effect = [100, 250, 250, 250, 250]
        with patch.object(search.time, "sleep"):
            search.load_lazy_sections(page)
        # Scrolled while the page grew, stopped after it held still twice, then back up.
        self.assertEqual(page.mouse.wheel.call_count, 4)
        self.assertEqual(page.mouse.wheel.call_args_list[-1].args, (0, -20000))

    def test_2026_profile_top_card(self):
        markup = """<main><section><div>
          <a componentkey="ProfileVerificationTriggerRef-x"><h2>Asha Shetty</h2></a>
          <p>He/Him</p><p>Data Analyst @ Acme | SQL</p>
          <p>Acme + 1 more · St Joseph Engineering College</p>
          <p>Mangaluru, Karnataka, India</p><p>·</p><p>Contact info</p>
          <p>Acme</p><p>500+ connections</p></div></section>
          <section><h2>About</h2><p>I build dashboards.</p><p>…see more</p></section>
          </main>"""
        fields = self._page_with(markup, search.profile_fields)
        self.assertEqual(
            {key: fields[key] for key in ("name", "headline", "current_company", "location", "about")},
            {"name": "Asha Shetty", "headline": "Data Analyst @ Acme | SQL",
             "current_company": "Acme", "location": "Mangaluru, Karnataka, India",
             "about": "I build dashboards."},
        )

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

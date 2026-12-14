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


if __name__ == "__main__":
    unittest.main()

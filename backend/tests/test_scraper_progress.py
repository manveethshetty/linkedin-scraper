import csv
import json
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT))

import search


class ScraperProgressTests(unittest.TestCase):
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


if __name__ == "__main__":
    unittest.main()

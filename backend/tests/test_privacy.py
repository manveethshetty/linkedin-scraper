import csv
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services import privacy


class CandidatePrivacyTests(unittest.TestCase):
    def test_removes_candidate_from_generated_json_and_csv(self):
        profile_url = "https://www.linkedin.com/in/example"
        with tempfile.TemporaryDirectory() as directory:
            output_dir = Path(directory)
            (output_dir / "progress.json").write_text(
                json.dumps(
                    {
                        "candidates": [{"source_url": profile_url}],
                        "visited_urls": [profile_url],
                    }
                ),
                encoding="utf-8",
            )
            csv_path = output_dir / "daily.csv"
            with csv_path.open("w", newline="", encoding="utf-8") as csv_file:
                writer = csv.DictWriter(csv_file, fieldnames=["Profile_URL", "Name"])
                writer.writeheader()
                writer.writerow({"Profile_URL": profile_url, "Name": "Example"})
                writer.writerow(
                    {
                        "Profile_URL": "https://www.linkedin.com/in/other",
                        "Name": "Other",
                    }
                )

            debug_root = output_dir / "debug-html"
            removed_folder = debug_root / privacy.profile_url_hash(profile_url)
            kept_folder = debug_root / privacy.profile_url_hash(
                "https://www.linkedin.com/in/other"
            )
            for folder in (removed_folder, kept_folder):
                folder.mkdir(parents=True)
                (folder / "profile.html").write_text("<html></html>", encoding="utf-8")
            results_root = debug_root / "search-results"
            results_root.mkdir()
            shown_page = results_root / "data-analyst-mangaluru-p1.html"
            other_page = results_root / "data-analyst-mangaluru-p2.html"
            path = privacy.urlsplit(privacy.normalize_source_url(profile_url)).path
            shown_page.write_text(f'<a href="https://www.linkedin.com{path}">x</a>', encoding="utf-8")
            other_page.write_text('<a href="https://www.linkedin.com/in/other">y</a>', encoding="utf-8")

            with patch.object(privacy, "OUTPUT_DIR", output_dir):
                privacy.remove_candidate_artifacts(profile_url)

            self.assertFalse(removed_folder.exists())
            self.assertTrue(kept_folder.exists())
            self.assertFalse(shown_page.exists())
            self.assertTrue(other_page.exists())

            cleaned_json = json.loads(
                (output_dir / "progress.json").read_text(encoding="utf-8")
            )
            with csv_path.open(newline="", encoding="utf-8-sig") as csv_file:
                cleaned_csv = list(csv.DictReader(csv_file))

        self.assertEqual(cleaned_json["candidates"], [])
        self.assertEqual(cleaned_json["visited_urls"], [])
        self.assertEqual(len(cleaned_csv), 1)
        self.assertEqual(
            cleaned_csv[0]["Profile_URL"],
            "https://www.linkedin.com/in/other",
        )


if __name__ == "__main__":
    unittest.main()

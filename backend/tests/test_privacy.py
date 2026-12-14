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

            with patch.object(privacy, "OUTPUT_DIR", output_dir):
                privacy.remove_candidate_artifacts(profile_url)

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

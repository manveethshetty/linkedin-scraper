import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT / "backend"))
sys.path.insert(0, str(PROJECT_ROOT / "tools"))

import provider_bakeoff  # noqa: E402
from app.services import data_providers  # noqa: E402
from app.services.search import profile_url_hash  # noqa: E402

BLOCKED = "https://www.linkedin.com/in/blocked-person"


def person(slug, location="Mangaluru, Karnataka, India", start="2020-01"):
    return data_providers.candidate_record(
        name=slug.title(),
        profile_url=f"https://www.linkedin.com/in/{slug}",
        source="Fake",
        location=location,
        skills=["SQL"],
        history=[data_providers.history_entry("Acme", "Data Analyst", start, None)],
    )


class FakeProvider(data_providers.Provider):
    name = "fake"
    env_vars = ("FAKE_KEY",)
    calls = 0

    def plan(self, criteria, limit):
        return "fake plan"

    def search(self, criteria, limit, skip=None):
        FakeProvider.calls += 1
        records = [
            person("asha"),
            person("asha"),  # Same person twice: counted once.
            person("ravi", location="Bengaluru, Karnataka, India", start="2025-06"),
            person("blocked-person"),
            {"name": "", "source_url": "https://www.linkedin.com/in/x"},  # Rejected.
        ]
        raw = {"items": [{"linkedinUrl": BLOCKED}]}
        return data_providers.SearchOutcome(records, raw, "5 credits", ["a note"])


class ProviderBakeoffTests(unittest.TestCase):
    def setUp(self):
        FakeProvider.calls = 0
        self.patches = [
            patch.dict(provider_bakeoff.data_providers.PROVIDERS, {"fake": FakeProvider}, clear=True),
            patch.dict(provider_bakeoff.os.environ, {"FAKE_KEY": "k"}),
            patch.object(provider_bakeoff, "load_dotenv"),
        ]
        for patcher in self.patches:
            patcher.start()
        self.addCleanup(lambda: [patcher.stop() for patcher in self.patches])

    def test_dry_run_calls_nothing(self):
        code = provider_bakeoff.main(["--role", "Data Analyst", "--location", "Mangaluru"])
        self.assertEqual(code, 0)
        self.assertEqual(FakeProvider.calls, 0)

    def test_live_run_needs_the_block_list(self):
        with patch.object(provider_bakeoff, "load_database_state", return_value=None):
            code = provider_bakeoff.main(
                ["--role", "Data Analyst", "--location", "Mangaluru", "--live"]
            )
        self.assertEqual(code, 2)
        self.assertEqual(FakeProvider.calls, 0)

    def test_live_run_measures_and_drops_blocked_people(self):
        state = {
            "blocked": {profile_url_hash(BLOCKED)},
            "stored": {"https://www.linkedin.com/in/ravi"},
        }
        with tempfile.TemporaryDirectory() as directory, patch.object(
            provider_bakeoff, "OUTPUT_DIR", Path(directory)
        ), patch.object(provider_bakeoff, "load_database_state", return_value=state):
            code = provider_bakeoff.main(
                [
                    "--role", "Data Analyst", "--location", "Mangaluru",
                    "--experience", "2", "--live", "--save-raw",
                ]
            )
            self.assertEqual(code, 0)
            [folder] = Path(directory).iterdir()
            saved = json.loads((folder / "fake.json").read_text(encoding="utf-8"))
            summary = (folder / "summary.md").read_text(encoding="utf-8")
            raw_saved = (folder / "fake.raw.json").exists()

        self.assertEqual(
            sorted(candidate["linkedin_url"] for candidate in saved),
            ["https://www.linkedin.com/in/asha", "https://www.linkedin.com/in/ravi"],
        )
        self.assertFalse(raw_saved)  # The raw response names a blocked person.
        self.assertIn("| Valid unique people | 2 |", summary)
        self.assertIn("| Rejected by normalize_candidate | 1 |", summary)
        self.assertIn("| Dropped (deletion requested) | 1 |", summary)
        self.assertIn("| Already in our database | 1 |", summary)
        self.assertIn("| Location matches the city | 1/2 |", summary)
        self.assertIn("| Meets the minimum years | 1/2 |", summary)
        self.assertIn("| Credits used (estimate) | 5 credits |", summary)
        self.assertIn("Raw response not saved", summary)

    def test_limit_is_bounded(self):
        with self.assertRaises(SystemExit):
            provider_bakeoff.parse_args(
                ["--role", "x", "--location", "Udupi", "--limit", "500"]
            )


if __name__ == "__main__":
    unittest.main()

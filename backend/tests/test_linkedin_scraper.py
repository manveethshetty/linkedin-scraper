import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services import linkedin_scraper
from app.services.linkedin_scraper import (
    LinkedInScraperError,
    LinkedInVerificationRequired,
    search_linkedin_candidates,
)


class ScraperProcessTests(unittest.TestCase):
    """Runs small stand-in scripts in place of search.py."""

    def run_script(self, body, **kwargs):
        with tempfile.TemporaryDirectory() as directory:
            script = Path(directory) / "fake_search.py"
            script.write_text(textwrap.dedent(body), encoding="utf-8")
            with patch.object(linkedin_scraper, "SCRIPT_PATH", script):
                return search_linkedin_candidates(**kwargs)

    def test_large_known_url_list_is_sent_on_stdin(self):
        # About 10x what fits on a Windows command line.
        known = [f"https://www.linkedin.com/in/person-{i:07d}" for i in range(6000)]
        progress = []
        result = self.run_script(
            """
            import json, sys
            assert sys.argv[1:] == ["--stdin"]
            request = json.load(sys.stdin)
            print("Searching...", file=sys.stderr)
            print(json.dumps({
                "status": "ok",
                "candidates": [{"count": len(request["known_profile_urls"]),
                                "blocked": request["blocked_profile_hashes"]}],
                "known_profile_urls": request["known_profile_urls"][:1],
            }))
            """,
            criteria={"technical_role": "Data Analyst"},
            known_profile_urls=known,
            blocked_profile_hashes=["abc"],
            on_progress=progress.append,
        )
        self.assertEqual(result["candidates"][0], {"count": 6000, "blocked": ["abc"]})
        self.assertEqual(result["known_profile_urls"], known[:1])

    def test_non_ascii_text_survives_the_pipes(self):
        name = "Zoë D’Souza · ಕನ್ನಡ 🚀"
        result = self.run_script(
            """
            import json, sys
            request = json.load(sys.stdin)
            print(request["criteria"]["technical_role"], file=sys.stderr)
            print(json.dumps({"status": "ok",
                              "candidates": [{"name": request["criteria"]["technical_role"]}],
                              "known_profile_urls": []}, ensure_ascii=False))
            """,
            criteria={"technical_role": name},
            known_profile_urls=[],
        )
        self.assertEqual(result["candidates"][0]["name"], name)

    def test_verification_exit_code_raises_verification_required(self):
        with self.assertRaises(LinkedInVerificationRequired) as raised:
            self.run_script(
                """
                import json, sys
                json.load(sys.stdin)
                print(json.dumps({"status": "verification_required",
                                  "reason": "phone",
                                  "message": "LinkedIn asked for phone verification."}))
                sys.exit(3)
                """,
                criteria={},
                known_profile_urls=[],
            )
        self.assertEqual(raised.exception.reason, "phone")
        self.assertIn("phone verification", str(raised.exception))

    def test_failure_reports_stderr_tail(self):
        with self.assertRaises(LinkedInScraperError) as raised:
            self.run_script(
                """
                import sys
                print("Stopped after 3 profiles in a row failed", file=sys.stderr)
                sys.exit(1)
                """,
                criteria={},
                known_profile_urls=[],
            )
        self.assertIn("3 profiles in a row", str(raised.exception))

    def test_safety_timeout_kills_the_scraper(self):
        with patch.dict("os.environ", {"SCRAPER_TIMEOUT_MINUTES": "0.02"}):
            with self.assertRaises(LinkedInScraperError) as raised:
                self.run_script(
                    """
                    import time
                    time.sleep(30)
                    """,
                    criteria={},
                    known_profile_urls=[],
                )
        self.assertIn("SCRAPER_TIMEOUT_MINUTES", str(raised.exception))


if __name__ == "__main__":
    unittest.main()

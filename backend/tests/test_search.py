import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import create_app
from app.extensions import db
from app.models import BlockedProfile, Candidate, SearchCandidate, SearchRun
from app.services.candidate_source import VerificationRequiredError
from app.services.gemini import GeminiServiceError
from app.services.search import (
    normalize_source_url,
    profile_url_hash,
    score_candidate,
)

TEST_CONFIG = {
    "TESTING": True,
    "SQLALCHEMY_DATABASE_URI": "sqlite://",
    "SEARCH_RUNS_INLINE": True,
}
PAYLOAD = {
    "technical_role": "Machine Learning Engineer",
    "minimum_experience": 2,
    "work_location": "Mangaluru",
}
ASSESSMENT = {
    "role_match": 80,
    "strengths": [],
    "concerns": [],
    "selection_reason": "",
    "summary": "Machine-learning engineer.",
}


def make_candidate(handle, **overrides):
    return {
        "name": handle.title(),
        "about": "Backend engineer",
        "source_url": f"https://www.linkedin.com/in/{handle}",
        "current_company": "ABC Technologies",
        "current_role": "Machine Learning Engineer",
        "total_experience_years": 3,
        "work_location": "Mangaluru",
        "employment_history": [],
        **overrides,
    }


class SearchServiceTests(unittest.TestCase):
    def test_normalizes_linkedin_profile_url(self):
        self.assertEqual(
            normalize_source_url(
                "https://linkedin.com/in/asha-shetty/?trk=search#profile"
            ),
            "https://www.linkedin.com/in/asha-shetty",
        )

    def test_scores_three_factors_with_python_formula(self):
        scores = score_candidate(
            {
                "total_experience_years": 3.0,
                "work_location": "Udupi, Karnataka",
            },
            {
                "minimum_experience": 2.0,
                "work_location": "Both",
            },
            {"role_match": 80},
        )
        self.assertEqual(scores["experience_match"], 100)
        self.assertEqual(scores["location_match"], 100)
        self.assertEqual(scores["final_score"], 90)
        self.assertEqual(scores["recommendation"], "Highly Recommended")

    def test_search_endpoint_upserts_and_returns_scored_candidates(self):
        app = create_app(TEST_CONFIG)
        with app.test_client() as client:
            candidate = {
                "name": "Asha Shetty",
                "about": "Backend engineer",
                "source_url": "https://linkedin.com/in/asha-shetty/?trk=search",
                "current_company": "ABC Technologies",
                "current_role": "Machine Learning Engineer",
                "total_experience_years": 3,
                "work_location": "Mangaluru",
                "employment_history": [
                    {
                        "company": "ABC Technologies",
                        "role": "Machine Learning Engineer",
                        "start_date": "2023-01",
                        "end_date": None,
                        "duration": "3 years",
                        "description": "Built models",
                    }
                ],
            }
            assessment = {
                "role_match": 80,
                "strengths": ["Relevant technical role."],
                "concerns": [],
                "selection_reason": "Current role aligns with the request.",
                "summary": "Machine-learning engineer.",
            }
            updated_candidate = {
                **candidate,
                "name": "Asha S. Shetty",
                "source_url": "https://www.linkedin.com/in/asha-shetty",
            }
            with patch(
                "app.services.search.search_candidates",
                side_effect=[[candidate], [updated_candidate]],
            ), patch(
                "app.services.search.assess_role_match", return_value=assessment
            ) as assess:
                payload = {
                    "technical_role": "Machine Learning Engineer",
                    "minimum_experience": 2,
                    "work_location": "Mangaluru",
                }
                first_response = client.post("/api/search", json=payload)
                self.assertEqual(first_response.status_code, 200)
                first_body = first_response.get_json()
                self.assertEqual(len(first_body["candidates"]), 1)
                self.assertEqual(first_body["candidates"][0]["final_score"], 90)

                second_response = client.post("/api/search", json=payload)
                self.assertEqual(second_response.status_code, 200)
                second_body = second_response.get_json()
                self.assertEqual(len(second_body["candidates"]), 1)
                self.assertEqual(
                    first_body["candidates"][0]["candidate_id"],
                    second_body["candidates"][0]["candidate_id"],
                )
                self.assertEqual(second_body["candidates"][0]["name"], "Asha S. Shetty")
                self.assertEqual(second_body["run"]["status"], "completed")
                # Only the name changed, which Gemini never sees: no second call.
                self.assertEqual(assess.call_count, 1)

                candidate_id = second_body["candidates"][0]["candidate_id"]
                details = client.get(f"/api/candidates/{candidate_id}")
                self.assertEqual(details.status_code, 200)
                self.assertEqual(
                    details.get_json()["candidate"]["employment_history"][0][
                        "start_date"
                    ],
                    "2023-01",
                )

    def test_internal_candidate_deletion_removes_database_record(self):
        app = create_app(TEST_CONFIG)
        with app.app_context():
            candidate = Candidate(
                normalized_source_url="https://www.linkedin.com/in/example",
                name="Example Candidate",
                source_url="https://www.linkedin.com/in/example",
                consent_source="approved source",
            )
            db.session.add(candidate)
            db.session.commit()
            candidate_id = candidate.id

        with app.test_client() as client:
            with patch.dict(os.environ, {"INTERNAL_API_TOKEN": "test-token"}):
                with patch("app.routes.remove_candidate_artifacts") as remove_files:
                    response = client.delete(
                        f"/api/internal/candidates/{candidate_id}",
                        headers={"Authorization": "Bearer test-token"},
                    )

        self.assertEqual(response.status_code, 200)
        remove_files.assert_called_once_with(
            "https://www.linkedin.com/in/example"
        )
        with app.app_context():
            self.assertIsNone(db.session.get(Candidate, candidate_id))
            self.assertIsNotNone(
                db.session.get(
                    BlockedProfile,
                    profile_url_hash("https://www.linkedin.com/in/example"),
                )
            )

    def test_deleted_profile_is_never_ingested_again(self):
        app = create_app(TEST_CONFIG)
        blocked_hash = profile_url_hash("https://www.linkedin.com/in/removed")
        with app.app_context():
            db.session.add(BlockedProfile(url_hash=blocked_hash))
            db.session.commit()

        with app.test_client() as client, patch(
            "app.services.search.search_candidates",
            return_value=[make_candidate("removed"), make_candidate("kept")],
        ) as source, patch(
            "app.services.search.assess_role_match", return_value=ASSESSMENT
        ):
            body = client.post("/api/search", json=PAYLOAD).get_json()

        self.assertEqual([c["name"] for c in body["candidates"]], ["Kept"])
        self.assertIn(blocked_hash, source.call_args.args[2])

    def test_verification_stops_run_and_pauses_daily_searches(self):
        app = create_app(TEST_CONFIG)
        with app.test_client() as client, patch.dict(
            os.environ, {"INTERNAL_API_TOKEN": "test-token"}
        ), patch(
            "app.services.search.search_candidates",
            side_effect=VerificationRequiredError("LinkedIn asked for phone verification."),
        ):
            response = client.post("/api/search", json=PAYLOAD)
            body = response.get_json()
            self.assertEqual(response.status_code, 200)
            self.assertEqual(body["run"]["status"], "verification_required")
            self.assertIn("phone verification", body["run"]["message"])

            results = client.get(f"/api/search/{body['search_id']}/candidates")
            self.assertEqual(
                results.get_json()["run"]["status"], "verification_required"
            )

            daily = client.post(
                "/api/internal/daily-search",
                headers={"Authorization": "Bearer test-token"},
            )
            self.assertEqual(daily.status_code, 409)

    def test_gemini_failure_keeps_earlier_assessments_for_next_run(self):
        app = create_app(TEST_CONFIG)
        records = [make_candidate("first"), make_candidate("second")]
        with app.test_client() as client, patch(
            "app.services.search.search_candidates", return_value=records
        ):
            with patch(
                "app.services.search.assess_role_match",
                side_effect=[ASSESSMENT, GeminiServiceError("Gemini is down.")],
            ):
                failed = client.post("/api/search", json=PAYLOAD).get_json()
            self.assertEqual(failed["run"]["status"], "failed")
            self.assertEqual(len(failed["candidates"]), 1)

            with patch(
                "app.services.search.assess_role_match", return_value=ASSESSMENT
            ) as assess:
                retried = client.post("/api/search", json=PAYLOAD).get_json()
            self.assertEqual(retried["run"]["status"], "completed")
            self.assertEqual(len(retried["candidates"]), 2)
            self.assertEqual(assess.call_count, 1)

        with app.app_context():
            self.assertEqual(SearchCandidate.query.count(), 2)
            self.assertEqual(SearchRun.query.count(), 2)

    def test_restart_fails_runs_left_unfinished(self):
        app = create_app(TEST_CONFIG)
        with app.test_client() as client, patch(
            "app.services.search.search_candidates", return_value=[]
        ):
            search_id = client.post("/api/search", json=PAYLOAD).get_json()["search_id"]
        with app.app_context():
            db.session.add(SearchRun(search_id=search_id, status="running"))
            db.session.commit()
            from app.services.runs import fail_interrupted_runs

            fail_interrupted_runs()
            self.assertEqual(
                SearchRun.query.filter_by(status="running").count(), 0
            )


if __name__ == "__main__":
    unittest.main()

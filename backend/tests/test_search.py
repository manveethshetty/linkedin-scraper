import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import create_app
from app.extensions import db
from app.models import Candidate
from app.services.search import normalize_source_url, score_candidate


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
        app = create_app(
            {
                "TESTING": True,
                "SQLALCHEMY_DATABASE_URI": "sqlite://",
            }
        )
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
            ):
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
        app = create_app(
            {
                "TESTING": True,
                "SQLALCHEMY_DATABASE_URI": "sqlite://",
            }
        )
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


if __name__ == "__main__":
    unittest.main()

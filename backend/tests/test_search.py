import json
import os
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import create_app
from app.extensions import db
from app.models import BlockedProfile, Candidate, RoleScore, RoleScreening, Search, SearchRun
from app.services.gemini import GeminiServiceError
from app.services import scraper_status
from app.services.search import (
    normalize_role_query,
    normalize_source_url,
    profile_url_hash,
    experience_credit,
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
    "profiles_to_fetch": 20,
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


def everyone_relevant(role, people):
    return set(range(len(people)))


class SearchServiceTests(unittest.TestCase):
    def setUp(self):
        # Never reach the real Gemini API: the title shortlist marks everyone
        # relevant unless a test patches it itself.
        patcher = patch("app.services.search.screen_for_role", side_effect=everyone_relevant)
        self.screen = patcher.start()
        self.addCleanup(patcher.stop)
        env = patch.dict(os.environ, {"GEMINI_API_KEY": ""})
        env.start()
        self.addCleanup(env.stop)

    def test_missing_optional_fields_reach_candidate_details(self):
        app = create_app(TEST_CONFIG)
        record = make_candidate(
            "asha", about=None, current_company=None, current_role=None,
            total_experience_years=None, skills=[], employment_history=[],
        )
        with app.test_client() as client, patch(
            "app.services.search.search_candidates", return_value=[record]
        ), patch("app.services.search.assess_role_match", return_value=ASSESSMENT):
            search_body = client.post("/api/search", json=PAYLOAD).get_json()
            candidate_id = search_body["candidates"][0]["candidate_id"]
            details = client.get(f"/api/candidates/{candidate_id}").get_json()["candidate"]

        self.assertEqual(search_body["run"]["status"], "completed")
        self.assertIsNone(details["about"])
        self.assertIsNone(details["current_company"])
        self.assertEqual(details["employment_history"], [])
        self.assertEqual(details["skills"], [])
        self.assertEqual(details["source_url"], record["source_url"])

    def test_ticked_titles_are_saved_and_reach_the_source(self):
        app = create_app(TEST_CONFIG)
        payload = {**PAYLOAD, "search_titles": [
            "Machine Learning Engineer", " Deep  Learning Engineer", "deep learning engineer", "",
        ]}
        with app.test_client() as client, patch(
            "app.services.search.search_candidates", return_value=[]
        ) as source:
            body = client.post("/api/search", json=payload).get_json()
            self.assertEqual(
                source.call_args.args[0]["search_titles"],
                ["Machine Learning Engineer", "Deep Learning Engineer"],
            )
            self.assertEqual(body["criteria"]["search_titles"],
                             ["Machine Learning Engineer", "Deep Learning Engineer"])
            # Run again without titles (an old client) keeps the saved ones;
            # new ticked titles replace them.
            again = client.post("/api/search", json={**PAYLOAD, "search_titles": [
                "ML Engineer"]}).get_json()
            self.assertEqual(again["search_id"], body["search_id"])
            listed = client.get(f"/api/search/{body['search_id']}/candidates").get_json()
        self.assertEqual(listed["criteria"]["search_titles"],
                         ["Machine Learning Engineer", "ML Engineer"])

    def test_old_payloads_and_old_searches_search_the_role_alone(self):
        app = create_app(TEST_CONFIG)
        with app.test_client() as client, patch(
            "app.services.search.search_candidates", return_value=[]
        ) as source:
            body = client.post("/api/search", json=PAYLOAD).get_json()
        self.assertEqual(source.call_args.args[0]["search_titles"], ["Machine Learning Engineer"])
        with app.app_context():
            search = db.session.get(Search, body["search_id"])
            search.search_titles = None  # a search saved before migration 008
            db.session.commit()
            from app.services.search import search_criteria
            self.assertEqual(search_criteria(search)["search_titles"],
                             ["Machine Learning Engineer"])

    def test_invalid_search_titles_are_refused(self):
        app = create_app(TEST_CONFIG)
        with app.test_client() as client:
            for titles in ("Data", [1], ["x" * 101], [f"Title {i}" for i in range(16)]):
                with self.subTest(titles=titles):
                    response = client.post("/api/search", json={**PAYLOAD, "search_titles": titles})
                    self.assertEqual(response.status_code, 400)

    def test_search_startup_error_returns_json_500(self):
        app = create_app(TEST_CONFIG)
        with app.test_client() as client, patch(
            "app.routes.get_or_create_search", side_effect=RuntimeError("database unavailable")
        ), patch.object(app.logger, "exception") as log_error:
            response = client.post("/api/search", json=PAYLOAD)

        self.assertEqual(response.status_code, 500)
        self.assertEqual(
            response.get_json(), {"error": "Could not start the candidate search."}
        )
        log_error.assert_called_once()

    def test_valid_candidate_survives_later_invalid_record(self):
        app = create_app(TEST_CONFIG)
        with app.test_client() as client, patch(
            "app.services.search.search_candidates",
            return_value=[make_candidate("kept"), make_candidate("bad", name="")],
        ), patch("app.services.search.assess_role_match") as assess:
            body = client.post("/api/search", json=PAYLOAD).get_json()

        self.assertEqual(body["run"]["status"], "failed")
        assess.assert_not_called()
        with app.app_context():
            self.assertEqual(
                [candidate.name for candidate in Candidate.query.all()], ["Kept"]
            )

    def test_score_only_assessment_is_accepted(self):
        app = create_app(TEST_CONFIG)
        assessment = {
            "score": 82,
            "ai_summary": "Matches the role.",
            "strengths": [],
            "concerns": [],
            "selection_reason": "Relevant work.",
            "timeline_json": [],
        }
        with app.test_client() as client, patch(
            "app.services.search.search_candidates", return_value=[make_candidate("asha")]
        ), patch("app.services.search.assess_role_match", return_value=assessment):
            body = client.post("/api/search", json=PAYLOAD).get_json()

        self.assertEqual(body["run"]["status"], "completed")
        self.assertEqual(body["candidates"][0]["ai_score"], 82)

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

    def test_experience_below_the_minimum_gets_partial_credit(self):
        self.assertEqual(experience_credit(3.2, 4), 80)
        self.assertEqual(experience_credit(2.8, 4), 70)
        self.assertEqual(experience_credit(8.8, 4), 100)
        self.assertEqual(experience_credit(4, 4), 100)
        self.assertEqual(experience_credit(0, 4), 0)
        self.assertEqual(experience_credit(None, 4), 0)
        self.assertEqual(experience_credit(1.5, 0), 100)
        scores = score_candidate(
            {"total_experience_years": 3.2, "work_location": "Mangaluru"},
            {"minimum_experience": 4.0, "work_location": "Mangaluru"},
            {"role_match": 88},
        )
        # 88 * 0.5 + 80 * 0.35 + 100 * 0.15 = 87
        self.assertEqual(scores["experience_match"], 80)
        self.assertEqual(scores["final_score"], 87)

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
                    "profiles_to_fetch": 10,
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
                linkedin_url="https://www.linkedin.com/in/example",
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

    def test_member_ids_are_stored_and_offered_as_known_urls(self):
        from app.services.search import member_id_url

        app = create_app(TEST_CONFIG)
        member = "ACwAAFakeMemberIdForTests0123456789"
        record = {**make_candidate("member"), "linkedin_member_id": member}
        with app.test_client() as client, patch(
            "app.services.search.assess_role_match", return_value=ASSESSMENT
        ):
            with patch("app.services.search.search_candidates", return_value=[record]):
                first = client.post("/api/search", json=PAYLOAD).get_json()
            with patch(
                "app.services.search.search_candidates",
                return_value={"candidates": [], "known_profile_urls": [member_id_url(member)]},
            ) as source:
                again = client.post("/api/search", json=PAYLOAD).get_json()
        self.assertIn(member_id_url(member), source.call_args.args[1])
        self.assertEqual(again["run"]["status"], "completed")
        self.assertEqual(len(again["candidates"]), 1)

        with app.app_context():
            stored = Candidate.query.one()
            self.assertEqual(stored.linkedin_member_id, member)
        with app.test_client() as client, patch.dict(
            os.environ, {"INTERNAL_API_TOKEN": "test-token"}
        ), patch("app.routes.remove_candidate_artifacts"):
            client.delete(
                f"/api/internal/candidates/{stored.id}",
                headers={"Authorization": "Bearer test-token"},
            )
        with app.app_context():
            hashes = {row.url_hash for row in BlockedProfile.query.all()}
        self.assertIn(profile_url_hash(member_id_url(member)), hashes)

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
            self.assertEqual(RoleScore.query.count(), 2)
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


    def test_role_query_is_trimmed_lowercased_and_collapsed(self):
        self.assertEqual(normalize_role_query("  Data   Analyst "), "data analyst")

    def test_one_gemini_score_serves_every_search_for_the_role(self):
        app = create_app(TEST_CONFIG)
        records = [
            make_candidate("mangaluru-person"),
            make_candidate("udupi-person", work_location="Udupi, Karnataka"),
        ]
        with app.test_client() as client, patch(
            "app.services.search.search_candidates", return_value=records
        ), patch(
            "app.services.search.assess_role_match", return_value=ASSESSMENT
        ) as assess:
            mangaluru = client.post("/api/search", json=PAYLOAD).get_json()
            udupi = client.post(
                "/api/search",
                json={**PAYLOAD, "technical_role": " machine  learning engineer",
                      "work_location": "Udupi"},
            ).get_json()

        self.assertEqual(assess.call_count, 2)  # once per person, not per search
        self.assertNotEqual(mangaluru["search_id"], udupi["search_id"])
        self.assertEqual(
            [(c["name"], c["location_match"]) for c in udupi["candidates"]],
            [("Udupi-Person", 100), ("Mangaluru-Person", 0)],
        )
        self.assertEqual(mangaluru["candidates"][0]["name"], "Mangaluru-Person")
        with app.app_context():
            self.assertEqual(
                {score.role_query for score in RoleScore.query.all()},
                {"machine learning engineer"},
            )

    def test_candidate_details_show_search_score_and_other_roles(self):
        app = create_app(TEST_CONFIG)
        analyst = {**ASSESSMENT, "role_match": 40, "summary": "Some analysis work."}
        with app.test_client() as client, patch(
            "app.services.search.search_candidates",
            return_value=[make_candidate("asha")],
        ), patch(
            "app.services.search.assess_role_match",
            side_effect=[ASSESSMENT, analyst],
        ):
            ml = client.post("/api/search", json=PAYLOAD).get_json()
            data = client.post(
                "/api/search", json={**PAYLOAD, "technical_role": "Data Analyst"}
            ).get_json()
            candidate_id = ml["candidates"][0]["candidate_id"]

            details = client.get(
                f"/api/candidates/{candidate_id}?search_id={ml['search_id']}"
            ).get_json()["candidate"]
            self.assertEqual(details["role_query"], "machine learning engineer")
            self.assertEqual(details["final_score"], 90)
            self.assertEqual(details["search_id"], ml["search_id"])
            self.assertEqual(
                [(r["role_query"], r["ai_score"]) for r in details["other_roles"]],
                [("data analyst", 40)],
            )

            # Without a search the profile opens on the best role fit (80 for
            # ML), even though Data Analyst was assessed more recently.
            best = client.get(f"/api/candidates/{candidate_id}").get_json()["candidate"]
            self.assertEqual(best["role_query"], "machine learning engineer")
            self.assertEqual(best["search_id"], ml["search_id"])

            picked = client.get(
                f"/api/candidates/{candidate_id}?role=Data%20Analyst"
            ).get_json()["candidate"]
            self.assertEqual(picked["role_query"], "data analyst")
            self.assertEqual(picked["ai_score"], 40)
            self.assertEqual(picked["search_id"], data["search_id"])
            # 40*0.5 + 100*0.35 + 100*0.15
            self.assertEqual(picked["final_score"], 70)
            self.assertEqual(
                [(r["role_query"], r["ai_score"], r["final_score"], r["search_id"])
                 for r in picked["scored_roles"]],
                [("machine learning engineer", 80, 90, ml["search_id"]),
                 ("data analyst", 40, 70, data["search_id"])],
            )
            self.assertEqual(client.get(
                f"/api/candidates/{candidate_id}?role=QA%20Engineer").status_code, 404)


    def test_deleting_candidate_removes_role_scores(self):
        app = create_app(TEST_CONFIG)
        with app.test_client() as client, patch.dict(
            os.environ, {"INTERNAL_API_TOKEN": "test-token"}
        ), patch(
            "app.services.search.search_candidates",
            return_value=[make_candidate("asha")],
        ), patch(
            "app.services.search.assess_role_match", return_value=ASSESSMENT
        ), patch("app.routes.remove_candidate_artifacts"):
            body = client.post("/api/search", json=PAYLOAD).get_json()
            candidate_id = body["candidates"][0]["candidate_id"]
            response = client.delete(
                f"/api/internal/candidates/{candidate_id}",
                headers={"Authorization": "Bearer test-token"},
            )
            self.assertEqual(response.status_code, 200)
            after = client.get(f"/api/search/{body['search_id']}/candidates").get_json()

        self.assertEqual(after["candidates"], [])
        with app.app_context():
            self.assertEqual(RoleScore.query.count(), 0)

    def test_lists_recent_searches_with_counts_and_runs(self):
        app = create_app(TEST_CONFIG)
        with app.test_client() as client, patch(
            "app.services.search.search_candidates",
            return_value=[make_candidate("asha"), make_candidate("ravi")],
        ), patch("app.services.search.assess_role_match", return_value=ASSESSMENT):
            created = client.post("/api/search", json=PAYLOAD).get_json()
            listing = client.get("/api/searches").get_json()["searches"]

        self.assertEqual(len(listing), 1)
        self.assertEqual(listing[0]["search_id"], created["search_id"])
        self.assertEqual(listing[0]["candidate_count"], 2)
        self.assertEqual(listing[0]["run"]["status"], "completed")
        self.assertEqual(listing[0]["criteria"]["work_location"], "Mangaluru")

    def test_delete_search_removes_history_and_runs_but_keeps_candidates(self):
        app = create_app(TEST_CONFIG)
        with app.test_client() as client, patch(
            "app.services.search.search_candidates", return_value=[make_candidate("asha")]
        ), patch("app.services.search.assess_role_match", return_value=ASSESSMENT):
            created = client.post("/api/search", json=PAYLOAD).get_json()
            search_id = created["search_id"]
            candidate_id = created["candidates"][0]["candidate_id"]
            response = client.delete(f"/api/searches/{search_id}")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.get_json(), {"deleted": True, "search_id": search_id})
            self.assertEqual(client.get("/api/searches").get_json()["searches"], [])
            self.assertEqual(client.get(f"/api/search/{search_id}/candidates").status_code, 404)
            self.assertEqual(client.get(f"/api/candidates/{candidate_id}").status_code, 200)
            self.assertEqual(client.delete(f"/api/searches/{search_id}").status_code, 404)
        with app.app_context():
            self.assertEqual(Search.query.count(), 0)
            self.assertEqual(SearchRun.query.count(), 0)
            self.assertEqual(Candidate.query.count(), 1)
            self.assertEqual(RoleScore.query.count(), 0)

    def test_active_search_cannot_be_deleted(self):
        app = create_app(TEST_CONFIG)
        with app.app_context():
            saved = Search(criteria_hash="active", technical_role="AI Engineer", minimum_experience=0, work_location="Mangaluru")
            db.session.add(saved)
            db.session.flush()
            search_id = saved.id
            db.session.add(SearchRun(search_id=search_id, status="running"))
            db.session.commit()
        with app.test_client() as client:
            response = client.delete(f"/api/searches/{search_id}")
            self.assertEqual(response.status_code, 409)
        with app.app_context():
            self.assertIsNotNone(db.session.get(Search, search_id))

    def test_delete_one_location_keeps_scores_for_same_role_elsewhere(self):
        app = create_app(TEST_CONFIG)
        with app.test_client() as client, patch(
            "app.services.search.search_candidates", return_value=[make_candidate("asha")]
        ), patch("app.services.search.assess_role_match", return_value=ASSESSMENT):
            first = client.post("/api/search", json=PAYLOAD).get_json()
            second = client.post("/api/search", json={**PAYLOAD, "work_location": "Both"}).get_json()
            self.assertEqual(client.delete(f"/api/searches/{first['search_id']}").status_code, 200)
            self.assertEqual(len(client.get(f"/api/search/{second['search_id']}/candidates").get_json()["candidates"]), 1)
        with app.app_context():
            self.assertEqual(RoleScore.query.count(), 1)

    def test_stored_person_is_scored_for_a_new_role_without_scraping(self):
        """The Aditya case: found by one role's search, ranked in another's."""
        app = create_app(TEST_CONFIG)
        full_stack = {**ASSESSMENT, "role_match": 90}
        ai = {**ASSESSMENT, "role_match": 85}
        with app.test_client() as client:
            with patch(
                "app.services.search.search_candidates",
                return_value=[make_candidate("aditya")],
            ), patch("app.services.search.assess_role_match", return_value=full_stack):
                client.post("/api/search", json={**PAYLOAD, "technical_role": "Full Stack Developer"})
            # LinkedIn's AI Engineer results do not list him this time.
            with patch("app.services.search.search_candidates", return_value=[]), patch(
                "app.services.search.assess_role_match", return_value=ai
            ) as assess:
                body = client.post(
                    "/api/search", json={**PAYLOAD, "technical_role": "AI Engineer"}
                ).get_json()

            self.assertEqual(assess.call_count, 1)
            self.assertEqual(assess.call_args.args[0], "AI Engineer")
            self.assertEqual(
                [(c["name"], c["role_match"]) for c in body["candidates"]],
                [("Aditya", 85)],
            )
            details = client.get(
                f"/api/candidates/{body['candidates'][0]['candidate_id']}"
                f"?search_id={body['search_id']}"
            ).get_json()["candidate"]

        self.assertEqual(details["role_match"], 85)
        self.assertEqual(details["search_criteria"]["technical_role"], "AI Engineer")
        self.assertEqual(
            [(r["role_query"], r["ai_score"]) for r in details["other_roles"]],
            [("full stack developer", 90)],
        )
        self.assertIsNotNone(details["other_roles"][0]["search_id"])

    def test_stored_people_scoring_is_capped_and_oldest_first(self):
        app = create_app(TEST_CONFIG)
        people = [make_candidate(f"person-{index}") for index in range(3)]
        with app.test_client() as client, patch.dict(
            os.environ, {"MAX_STORED_ASSESSMENTS_PER_RUN": "1"}
        ):
            for person in people:
                with patch(
                    "app.services.search.search_candidates", return_value=[person]
                ), patch("app.services.search.assess_role_match", return_value=ASSESSMENT):
                    client.post("/api/search", json={**PAYLOAD, "technical_role": "Tester"})
            with patch("app.services.search.search_candidates", return_value=[]), patch(
                "app.services.search.assess_role_match", return_value=ASSESSMENT
            ) as assess:
                first = client.post("/api/search", json=PAYLOAD).get_json()
                second = client.post("/api/search", json=PAYLOAD).get_json()

        self.assertEqual(assess.call_count, 2)
        self.assertEqual([c["name"] for c in first["candidates"]], ["Person-0"])
        self.assertEqual(len(second["candidates"]), 2)

    def test_stored_people_elsewhere_are_not_scored(self):
        app = create_app(TEST_CONFIG)
        with app.test_client() as client:
            with patch(
                "app.services.search.search_candidates",
                return_value=[make_candidate("far", work_location="Bengaluru")],
            ), patch("app.services.search.assess_role_match", return_value=ASSESSMENT):
                client.post("/api/search", json={**PAYLOAD, "technical_role": "Tester"})
            with patch("app.services.search.search_candidates", return_value=[]), patch(
                "app.services.search.assess_role_match", return_value=ASSESSMENT
            ) as assess:
                body = client.post("/api/search", json=PAYLOAD).get_json()
        assess.assert_not_called()
        self.assertEqual(body["candidates"], [])

    def _store(self, client, people, role="Tester"):
        """Store people through a search for another role."""
        with patch("app.services.search.search_candidates", return_value=people), patch(
            "app.services.search.assess_role_match", return_value=ASSESSMENT
        ):
            client.post("/api/search", json={**PAYLOAD, "technical_role": role})

    def test_only_stored_people_in_a_related_field_are_assessed(self):
        app = create_app(TEST_CONFIG)
        ai = make_candidate("ai-person", current_role="AI Engineer")
        qa = make_candidate("qa-person", current_role="QA Engineer", employment_history=[
            {"company": "Acme", "role": "Software Tester"}])

        def shortlist(role, people):
            return {i for i, person in enumerate(people) if "AI" in (person["current_role"] or "")}

        with app.test_client() as client:
            self._store(client, [ai, qa])
            self.screen.side_effect = shortlist
            with patch("app.services.search.search_candidates", return_value=[]), patch(
                "app.services.search.assess_role_match", return_value=ASSESSMENT
            ) as assess:
                body = client.post("/api/search", json=PAYLOAD).get_json()
            # Only titles are sent to the shortlist.
            sent = self.screen.call_args.args[1]
            self.assertEqual(sorted(sent, key=lambda p: p["current_role"]), [
                {"current_role": "AI Engineer", "past_titles": []},
                {"current_role": "QA Engineer", "past_titles": ["Software Tester"]},
            ])
            self.assertEqual(assess.call_count, 1)
            self.assertEqual([c["name"] for c in body["candidates"]], ["Ai-Person"])
            self.assertEqual(body["run"]["progress"]["stats"]["screened_out"], 1)

            # Verdicts are remembered: no second shortlist call, no new scoring.
            self.screen.reset_mock()
            with patch("app.services.search.search_candidates", return_value=[]), patch(
                "app.services.search.assess_role_match", return_value=ASSESSMENT
            ) as assess:
                client.post("/api/search", json=PAYLOAD)
            self.screen.assert_not_called()
            assess.assert_not_called()

        with app.app_context():
            verdicts = {s.linkedin_url.rsplit("/", 1)[1]: s.relevant
                        for s in RoleScreening.query.filter_by(role_query="machine learning engineer")}
        self.assertEqual(verdicts, {"ai-person": True, "qa-person": False})

    def test_changed_job_titles_are_screened_again(self):
        app = create_app(TEST_CONFIG)
        with app.test_client() as client:
            self._store(client, [make_candidate("mover", current_role="QA Engineer")])
            self.screen.side_effect = lambda role, people: set()
            with patch("app.services.search.search_candidates", return_value=[]), patch(
                "app.services.search.assess_role_match", return_value=ASSESSMENT
            ) as assess:
                client.post("/api/search", json=PAYLOAD)
            assess.assert_not_called()
            # A new search for the first role brings back a changed profile.
            self._store(client, [make_candidate("mover", current_role="ML Engineer")])
            self.screen.side_effect = everyone_relevant
            self.screen.reset_mock()
            with patch("app.services.search.search_candidates", return_value=[]), patch(
                "app.services.search.assess_role_match", return_value=ASSESSMENT
            ) as assess:
                client.post("/api/search", json=PAYLOAD)
            self.assertEqual(self.screen.call_count, 1)
            self.assertEqual(assess.call_count, 1)

    def test_failed_shortlist_skips_stored_people_but_completes(self):
        app = create_app(TEST_CONFIG)
        with app.test_client() as client:
            self._store(client, [make_candidate("stored")])
            self.screen.side_effect = GeminiServiceError("quota")
            with patch(
                "app.services.search.search_candidates", return_value=[make_candidate("fresh")]
            ), patch("app.services.search.assess_role_match", return_value=ASSESSMENT) as assess:
                body = client.post("/api/search", json=PAYLOAD).get_json()
        self.assertEqual(body["run"]["status"], "completed")
        self.assertEqual(assess.call_count, 1)  # only the new person
        self.assertEqual([c["name"] for c in body["candidates"]], ["Fresh"])
        with app.app_context():
            self.assertEqual(RoleScreening.query.count(), 0)

    def test_people_the_search_returns_are_not_screened(self):
        app = create_app(TEST_CONFIG)
        with app.test_client() as client, patch(
            "app.services.search.search_candidates",
            return_value=[make_candidate("found", current_role="QA Engineer")],
        ), patch("app.services.search.assess_role_match", return_value=ASSESSMENT) as assess:
            client.post("/api/search", json=PAYLOAD)
        self.screen.assert_not_called()
        self.assertEqual(assess.call_count, 1)

    def test_assessments_run_in_parallel_and_failures_keep_finished_work(self):
        app = create_app(TEST_CONFIG)
        people = [make_candidate(f"p{index}") for index in range(7)]
        calls = []

        def flaky(role, candidate):
            calls.append(candidate["name"])
            if candidate["name"] == "P5":
                raise GeminiServiceError("down")
            return ASSESSMENT

        with app.test_client() as client, patch.dict(os.environ, {"GEMINI_CONCURRENCY": "3"}), patch(
            "app.services.search.search_candidates", return_value=people
        ), patch("app.services.search.assess_role_match", side_effect=flaky):
            body = client.post("/api/search", json=PAYLOAD).get_json()
        self.assertEqual(body["run"]["status"], "failed")
        self.assertEqual(len(calls), len(set(calls)))  # nobody assessed twice
        with app.app_context():
            self.assertEqual(RoleScore.query.count(), len(calls) - 1)

    def test_deleting_a_search_clears_its_role_screenings(self):
        app = create_app(TEST_CONFIG)
        with app.test_client() as client:
            self._store(client, [make_candidate("stored")])
            with patch("app.services.search.search_candidates", return_value=[]), patch(
                "app.services.search.assess_role_match", return_value=ASSESSMENT
            ):
                search_id = client.post("/api/search", json=PAYLOAD).get_json()["search_id"]
            with app.app_context():
                self.assertEqual(RoleScreening.query.count(), 1)
            self.assertEqual(client.delete(f"/api/searches/{search_id}").status_code, 200)
        with app.app_context():
            self.assertEqual(RoleScreening.query.count(), 0)

    def test_experience_is_a_filter_not_a_new_search(self):
        app = create_app(TEST_CONFIG)
        with app.test_client() as client, patch(
            "app.services.search.search_candidates", return_value=[make_candidate("asha")]
        ), patch("app.services.search.assess_role_match", return_value=ASSESSMENT):
            two = client.post("/api/search", json=PAYLOAD).get_json()
            five = client.post(
                "/api/search", json={**PAYLOAD, "minimum_experience": 5}
            ).get_json()
            listing = client.get("/api/searches").get_json()["searches"]

        self.assertEqual(two["search_id"], five["search_id"])
        self.assertEqual(five["criteria"]["minimum_experience"], 5)
        # Asha has 3 years: met at 2+, 3 of 5 (partial credit 60) at 5+.
        self.assertEqual(two["candidates"][0]["experience_match"], 100)
        self.assertEqual(five["candidates"][0]["experience_match"], 60)
        self.assertEqual(len(listing), 1)


    def _search_with_role_fits(self, client, fits):
        people = [make_candidate(f"fit-{fit}") for fit in fits]
        results = iter([{**ASSESSMENT, "role_match": fit} for fit in fits])
        with patch("app.services.search.search_candidates", return_value=people), patch(
            "app.services.search.assess_role_match", side_effect=lambda *a: next(results)
        ):
            return client.post("/api/search", json=PAYLOAD).get_json()

    def test_results_hide_role_fit_below_cutoff(self):
        app = create_app(TEST_CONFIG)
        with app.test_client() as client:
            body = self._search_with_role_fits(client, [30, 50, 80])
            everyone = client.get(
                f"/api/search/{body['search_id']}/candidates?include_hidden=1"
            ).get_json()
            listing = client.get("/api/searches").get_json()["searches"]

        self.assertEqual(sorted(c["role_match"] for c in body["candidates"]), [50, 80])
        self.assertEqual(body["hidden_count"], 1)
        self.assertEqual(body["min_role_fit"], 50)
        self.assertEqual(sorted(c["role_match"] for c in everyone["candidates"]), [30, 50, 80])
        self.assertEqual(everyone["hidden_count"], 1)
        self.assertEqual(listing[0]["candidate_count"], 2)

    def test_min_role_fit_zero_hides_nobody(self):
        app = create_app(TEST_CONFIG)
        with app.test_client() as client, patch.dict(os.environ, {"MIN_ROLE_FIT": "0"}):
            body = self._search_with_role_fits(client, [0, 30, 80])
        self.assertEqual(len(body["candidates"]), 3)
        self.assertEqual(body["hidden_count"], 0)


    def test_search_needs_a_number_of_profiles(self):
        app = create_app(TEST_CONFIG)
        with app.test_client() as client, patch(
            "app.services.search.search_candidates"
        ) as source:
            without = {key: value for key, value in PAYLOAD.items() if key != "profiles_to_fetch"}
            for body in (without, {**PAYLOAD, "profiles_to_fetch": None},
                         {**PAYLOAD, "profiles_to_fetch": "lots"}):
                response = client.post("/api/search", json=body)
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.get_json()["error"],
                                 "Please enter how many profiles to fetch.")
            for out_of_range in (0, 501, 2.5):
                response = client.post("/api/search", json={**PAYLOAD, "profiles_to_fetch": out_of_range})
                self.assertEqual(response.status_code, 400)
            source.assert_not_called()
        with app.app_context():
            self.assertEqual(Search.query.count(), 0)
            self.assertEqual(SearchRun.query.count(), 0)

    def test_the_number_of_profiles_reaches_the_source_and_the_run(self):
        app = create_app(TEST_CONFIG)
        with app.test_client() as client, patch(
            "app.services.search.search_candidates", return_value=[]
        ) as source:
            body = client.post("/api/search", json={**PAYLOAD, "profiles_to_fetch": "120"}).get_json()
        self.assertEqual(source.call_args.kwargs["profiles_to_fetch"], 120)
        self.assertEqual(body["run"]["profiles_to_fetch"], 120)
        self.assertIsNone(body["run"]["waiting_for"])

    def test_n8n_routes_are_gone(self):
        app = create_app(TEST_CONFIG)
        with app.test_client() as client, patch.dict(os.environ, {"INTERNAL_API_TOKEN": "t"}):
            headers = {"Authorization": "Bearer t"}
            self.assertEqual(client.post("/api/internal/search", json=PAYLOAD,
                                         headers=headers).status_code, 404)
            self.assertEqual(client.post("/api/internal/daily-search",
                                         headers=headers).status_code, 404)

    def test_status_counts_todays_api_profiles_without_a_cap(self):
        app = create_app(TEST_CONFIG)
        with tempfile.TemporaryDirectory() as directory, patch.object(
            scraper_status, "OUTPUT_DIR", Path(directory)
        ), app.test_client() as client:
            usage = Path(directory) / "api-daily-usage.json"
            usage.write_text(json.dumps({"date": date.today().isoformat(), "profiles": 3}),
                             encoding="utf-8")
            today = client.get("/api/scraper/status").get_json()
            usage.write_text(json.dumps({"date": "2000-01-01", "profiles": 9}), encoding="utf-8")
            stale = client.get("/api/scraper/status").get_json()
        self.assertEqual(today["profiles_used_today"], 3)
        self.assertIsNone(today["daily_limit"])
        self.assertFalse(today["verification_pending"])
        self.assertEqual(stale["profiles_used_today"], 0)


if __name__ == "__main__":
    unittest.main()

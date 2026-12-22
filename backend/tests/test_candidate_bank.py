import os
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import create_app
from app.extensions import db
from app.models import Candidate, CandidateTag, RoleScore, Search, Tag
from app.services.candidate_bank import currently_employed, job_tenure

TEST_CONFIG = {
    "TESTING": True,
    "SQLALCHEMY_DATABASE_URI": "sqlite://",
    "SEARCH_RUNS_INLINE": True,
}


def job(company, role, start, end=None):
    return {"company": company, "role": role, "start_date": start, "end_date": end}


class DerivedFieldTests(unittest.TestCase):
    def test_promotions_at_one_company_are_one_job(self):
        history = [
            job("Acme", "Senior Engineer", "2024-01", "2024-06"),
            job("Acme", "Engineer", "2022-01", "2023-12"),
            job("Beta", "Engineer", "2021-01", "2021-12"),
        ]
        self.assertEqual(job_tenure(history), (21, False))  # 30 and 12 months

    def test_three_short_finished_jobs_make_a_job_hopper(self):
        history = [
            job("Now", "Engineer", "2025-01"),
            job("A", "Engineer", "2023-06", "2024-10"),   # 17 months
            job("B", "Engineer", "2022-06", "2023-05"),   # 12 months
            job("C", "Engineer", "2021-06", "2022-05"),   # 12 months
        ]
        average, hopper = job_tenure(history)
        self.assertEqual(average, 14)
        self.assertTrue(hopper)

    def test_two_short_jobs_or_long_average_are_not_hopping(self):
        two = [job("A", "Dev", "2023-01", "2023-06"), job("B", "Dev", "2022-01", "2022-06")]
        self.assertFalse(job_tenure(two)[1])
        long = [
            job("A", "Dev", "2021-01", "2022-06"),  # 18 months: not under 18
            job("B", "Dev", "2019-07", "2020-12"),
            job("C", "Dev", "2018-01", "2019-06"),
        ]
        self.assertEqual(job_tenure(long), (18, False))

    def test_internships_are_ignored(self):
        history = [
            job("A", "Software Intern", "2023-01", "2023-03"),
            job("B", "Trainee", "2022-06", "2022-08"),
            job("C", "Data Science Internship", "2022-01", "2022-03"),
            job("D", "Engineer", "2019-01", "2021-12"),
        ]
        self.assertEqual(job_tenure(history), (36, False))

    def test_current_employment(self):
        self.assertTrue(currently_employed([job("A", "Dev", "2024-01")]))
        self.assertFalse(currently_employed([job("A", "Dev", "2022-01", "2023-01")]))
        self.assertIsNone(currently_employed([]))


class CandidateBankTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app(TEST_CONFIG)
        self.client = self.app.test_client()
        self.ctx = self.app.app_context()
        self.ctx.push()
        self.addCleanup(self.ctx.pop)
        now = datetime.now(timezone.utc)
        self.people = {}
        for index, (handle, years, location, company, role, history, fits) in enumerate([
            ("asha", 3, "Mangaluru, Karnataka, India", "Infosys", "Data Analyst",
             [job("Infosys", "Data Analyst", "2023-01"), job("TCS", "QA Engineer", "2021-01", "2022-12")],
             {"data analyst": 85}),
            ("ravi", 6, "Udupi, Karnataka, India", "Robosoft", "ML Engineer",
             [job("Robosoft", "ML Engineer", "2020-01")], {"ml engineer": 90, "data analyst": 60}),
            ("meera", None, "Bengaluru, Karnataka, India", None, "Designer",
             [job("A", "Designer", "2023-01", "2023-08"), job("B", "Designer", "2022-01", "2022-10"),
              job("C", "Designer", "2021-01", "2021-09")], {}),
        ]):
            candidate = Candidate(
                linkedin_url=f"https://www.linkedin.com/in/{handle}",
                source_url=f"https://www.linkedin.com/in/{handle}",
                name=handle.title(), headline=role, current_role=role,
                current_company=company, total_experience_years=years,
                work_location=location, employment_history=history,
                skills=["Python", "SQL"] if handle != "meera" else ["Figma"],
                created_at=now - timedelta(days=10 - index),
            )
            db.session.add(candidate)
            for role_query, fit in fits.items():
                db.session.add(RoleScore(linkedin_url=candidate.linkedin_url,
                                         role_query=role_query, ai_score=fit))
            self.people[handle] = candidate
        db.session.add(Search(criteria_hash="h", technical_role="Data Analyst",
                              minimum_experience=2, work_location="Mangaluru"))
        db.session.commit()
        self.ids = {handle: person.id for handle, person in self.people.items()}

    def names(self, query=""):
        body = self.client.get(f"/api/candidates{query}").get_json()
        return [c["name"] for c in body["candidates"]]

    def test_lists_everyone_best_fit_first_with_derived_fields(self):
        body = self.client.get("/api/candidates").get_json()
        self.assertEqual([c["name"] for c in body["candidates"]], ["Ravi", "Asha", "Meera"])
        self.assertEqual(body["total"], 3)
        self.assertEqual(body["pool_size"], 3)
        ravi = body["candidates"][0]
        self.assertEqual(ravi["best_fit"], 90)
        self.assertEqual([s["role_query"] for s in ravi["scores"]], ["ml engineer", "data analyst"])
        self.assertTrue(ravi["currently_employed"])
        meera = body["candidates"][2]
        self.assertTrue(meera["job_hopper"])
        self.assertFalse(meera["currently_employed"])
        self.assertEqual(
            {r["role_query"]: r["count"] for r in body["facets"]["roles"]},
            {"data analyst": 2, "ml engineer": 1},
        )
        self.assertIsNotNone(body["facets"]["roles"][0]["search_id"])

    def test_experience_range_excludes_unknown_years(self):
        self.assertEqual(self.names("?min_years=4"), ["Ravi"])
        self.assertEqual(self.names("?max_years=4"), ["Asha"])
        self.assertEqual(self.names("?min_years=2&max_years=6"), ["Ravi", "Asha"])

    def test_location_groups(self):
        self.assertEqual(self.names("?location=udupi"), ["Ravi"])
        self.assertEqual(self.names("?location=mangaluru,elsewhere"), ["Asha", "Meera"])

    def test_company_matches_past_jobs_unless_current_only(self):
        self.assertEqual(self.names("?company=tcs"), ["Asha"])
        self.assertEqual(self.names("?company=tcs&current_company_only=1"), [])
        self.assertEqual(self.names("?company=infosys&current_company_only=1"), ["Asha"])

    def test_title_matches_past_roles(self):
        self.assertEqual(self.names("?title=qa"), ["Asha"])

    def test_score_for_one_role_or_best_across_roles(self):
        self.assertEqual(self.names("?role=Data%20Analyst"), ["Asha", "Ravi"])
        self.assertEqual(self.names("?role=data%20analyst&min_fit=70"), ["Asha"])
        self.assertEqual(self.names("?min_fit=70"), ["Ravi", "Asha"])

    def test_job_hopper_employment_and_keyword(self):
        self.assertEqual(self.names("?job_hopper=only"), ["Meera"])
        self.assertEqual(self.names("?job_hopper=hide"), ["Ravi", "Asha"])
        self.assertEqual(self.names("?employment=not_employed"), ["Meera"])
        self.assertEqual(self.names("?employment=employed"), ["Ravi", "Asha"])
        self.assertEqual(self.names("?q=figma"), ["Meera"])
        self.assertEqual(self.names("?q=python%20robosoft"), ["Ravi"])

    def test_sorts_and_bad_filters(self):
        self.assertEqual(self.names("?sort=name"), ["Asha", "Meera", "Ravi"])
        self.assertEqual(self.names("?sort=experience"), ["Ravi", "Asha", "Meera"])
        self.assertEqual(self.names("?sort=recent"), ["Meera", "Ravi", "Asha"])
        self.assertEqual(self.client.get("/api/candidates?min_years=x").status_code, 400)
        self.assertEqual(self.client.get("/api/candidates?location=goa").status_code, 400)
        self.assertEqual(self.client.get("/api/candidates?sort=age").status_code, 400)

    def test_pages_of_fifty(self):
        for index in range(60):
            db.session.add(Candidate(
                linkedin_url=f"https://www.linkedin.com/in/extra-{index}",
                source_url=f"https://www.linkedin.com/in/extra-{index}",
                name=f"Extra {index:02d}", employment_history=[], skills=[],
            ))
        db.session.commit()
        first = self.client.get("/api/candidates?sort=name").get_json()
        second = self.client.get("/api/candidates?sort=name&page=2").get_json()
        self.assertEqual((len(first["candidates"]), len(second["candidates"])), (50, 13))
        self.assertEqual(first["total"], 63)

    def test_reject_hides_everywhere_and_restore_brings_back(self):
        response = self.client.post("/api/candidates/reject",
                                    json={"candidate_ids": [self.ids["asha"]], "reason": " Low  English "})
        self.assertEqual(response.status_code, 200)
        body = self.client.get("/api/candidates").get_json()
        self.assertEqual([c["name"] for c in body["candidates"]], ["Ravi", "Meera"])
        self.assertEqual(body["facets"]["rejected_count"], 1)
        self.assertEqual(body["pool_size"], 2)
        shown = self.client.get("/api/candidates?show_rejected=1").get_json()["candidates"]
        asha = next(c for c in shown if c["name"] == "Asha")
        self.assertTrue(asha["rejected"])
        self.assertEqual(asha["rejection_reason"], "Low English")
        only = self.client.get("/api/candidates?show_rejected=only").get_json()
        self.assertEqual([c["name"] for c in only["candidates"]], ["Asha"])
        self.assertEqual(only["total"], 1)
        self.assertEqual(
            self.client.get("/api/candidates?show_rejected=yes").status_code, 400)
        self.client.post("/api/candidates/reject", json={"candidate_ids": [self.ids["ravi"]]})
        newest_first = self.client.get(
            "/api/candidates?show_rejected=only&sort=rejected").get_json()["candidates"]
        self.assertEqual([c["name"] for c in newest_first], ["Ravi", "Asha"])
        self.client.post("/api/candidates/restore", json={"candidate_ids": [self.ids["ravi"]]})

        search_id = Search.query.one().id
        results = self.client.get(f"/api/search/{search_id}/candidates").get_json()
        self.assertEqual([c["name"] for c in results["candidates"]], ["Ravi"])
        self.assertEqual(results["rejected_count"], 1)
        with_rejected = self.client.get(
            f"/api/search/{search_id}/candidates?include_rejected=1").get_json()
        self.assertEqual(len(with_rejected["candidates"]), 2)

        detail = self.client.get(f"/api/candidates/{self.ids['asha']}").get_json()["candidate"]
        self.assertTrue(detail["rejected"])

        self.client.post("/api/candidates/restore", json={"candidate_ids": [self.ids["asha"]]})
        self.assertEqual(self.names(), ["Ravi", "Asha", "Meera"])
        self.assertEqual(self.client.post("/api/candidates/reject", json={}).status_code, 400)

    def test_rejected_stored_people_are_not_scored_for_new_roles(self):
        self.client.post("/api/candidates/reject", json={"candidate_ids": [self.ids["asha"]]})
        with patch.dict(os.environ, {"GEMINI_API_KEY": ""}), patch(
            "app.services.search.search_candidates", return_value=[]
        ), patch(
            "app.services.search.screen_for_role",
            side_effect=lambda role, people: set(range(len(people))),
        ) as screen, patch(
            "app.services.search.assess_role_match",
            return_value={"role_match": 80, "strengths": [], "concerns": [],
                          "selection_reason": "", "summary": ""},
        ) as assess:
            response = self.client.post("/api/search", json={
                "technical_role": "Business Analyst", "minimum_experience": 1,
                "work_location": "Mangaluru", "profiles_to_fetch": 5})
            self.assertEqual(response.get_json()["run"]["status"], "completed")
        # Asha is the only stored person in Mangaluru, and she is rejected.
        screen.assert_not_called()
        assess.assert_not_called()

    def test_tags_are_reused_by_name_and_applied_in_bulk(self):
        created = self.client.post("/api/tags", json={"name": " December  2026 "})
        self.assertEqual(created.status_code, 201)
        tag_id = created.get_json()["tag"]["id"]
        again = self.client.post("/api/tags", json={"name": "december 2026"})
        self.assertEqual((again.status_code, again.get_json()["tag"]["id"]), (200, tag_id))
        self.assertEqual(self.client.post("/api/tags", json={"name": "  "}).status_code, 400)

        ids = [self.ids["asha"], self.ids["ravi"]]
        self.client.post(f"/api/tags/{tag_id}/candidates", json={"candidate_ids": ids})
        self.client.post(f"/api/tags/{tag_id}/candidates", json={"candidate_ids": ids})
        self.assertEqual(self.names(f"?tags={tag_id}"), ["Ravi", "Asha"])
        tags = self.client.get("/api/tags").get_json()["tags"]
        self.assertEqual(tags, [{"id": tag_id, "name": "December 2026", "count": 2}])
        ravi = self.client.get(f"/api/candidates/{self.ids['ravi']}").get_json()["candidate"]
        self.assertEqual(ravi["tags"], [{"id": tag_id, "name": "December 2026"}])

        self.client.delete(f"/api/tags/{tag_id}/candidates",
                           json={"candidate_ids": [self.ids["ravi"]]})
        self.assertEqual(self.names(f"?tags={tag_id}"), ["Asha"])

        self.assertEqual(self.client.delete(f"/api/tags/{tag_id}").status_code, 200)
        self.assertEqual(Tag.query.count(), 0)
        self.assertEqual(CandidateTag.query.count(), 0)
        self.assertEqual(Candidate.query.count(), 3)
        self.assertEqual(self.client.delete(f"/api/tags/{tag_id}").status_code, 404)
        self.assertEqual(
            self.client.post("/api/tags/missing/candidates",
                             json={"candidate_ids": ids}).status_code, 404)

    def test_privacy_delete_removes_tag_links(self):
        tag_id = self.client.post("/api/tags", json={"name": "Shortlist"}).get_json()["tag"]["id"]
        self.client.post(f"/api/tags/{tag_id}/candidates",
                         json={"candidate_ids": [self.ids["asha"]]})
        with patch.dict(os.environ, {"INTERNAL_API_TOKEN": "secret"}), patch(
            "app.routes.remove_candidate_artifacts"
        ):
            response = self.client.delete(
                f"/api/internal/candidates/{self.ids['asha']}",
                headers={"Authorization": "Bearer secret"},
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(CandidateTag.query.count(), 0)
        self.assertEqual(Tag.query.count(), 1)


if __name__ == "__main__":
    unittest.main()

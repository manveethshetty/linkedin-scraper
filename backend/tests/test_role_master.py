import collections
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import create_app
from app.extensions import db
from app.models import Role
from app.services.gemini import GeminiServiceError
from app.services.role_master import load_catalog, seed_roles

TEST_CONFIG = {
    "TESTING": True,
    "SQLALCHEMY_DATABASE_URI": "sqlite://",
    "SEARCH_RUNS_INLINE": True,
}
# Roles past searches used: their names must stay, so stored scores line up.
PAST_ROLES = [
    "AI Engineer", "Data Analyst", "Data Scientist", "DevOps Engineer",
    "Full Stack Developer", "Java Developer", "ML Engineer", "QA Engineer", "UI Designer",
]


class CatalogTests(unittest.TestCase):
    def setUp(self):
        self.catalog = load_catalog()
        self.roles = self.catalog["roles"]

    def test_keys_and_names_are_unique(self):
        keys = collections.Counter(role["key"] for role in self.roles)
        names = collections.Counter(role["name"].casefold() for role in self.roles)
        self.assertEqual([k for k, n in keys.items() if n > 1], [])
        self.assertEqual([k for k, n in names.items() if n > 1], [])

    def test_every_role_is_complete(self):
        departments = set(self.catalog["departments"])
        keys = {role["key"] for role in self.roles}
        for role in self.roles:
            with self.subTest(role=role["name"]):
                self.assertIn(role["department"], departments)
                self.assertGreaterEqual(len(role["titles"]), 3)
                self.assertLessEqual(len(role["titles"]), 10)
                for related in role["related"]:
                    self.assertIn(related, keys)
                    self.assertNotEqual(related, role["key"])

    def test_no_title_repeats_across_roles_or_names_a_role(self):
        names = {role["name"].casefold() for role in self.roles}
        seen = {}
        for role in self.roles:
            for title in role["titles"]:
                folded = title.casefold()
                self.assertNotIn(folded, names, f"{title} is a role name")
                self.assertNotIn(folded, seen, f"{title} in {seen.get(folded)} and {role['key']}")
                seen[folded] = role["key"]

    def test_past_search_roles_are_in_the_catalog(self):
        names = {role["name"].casefold() for role in self.roles}
        for role in PAST_ROLES:
            self.assertIn(role.casefold(), names)


class RoleMasterApiTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app(TEST_CONFIG)
        self.client = self.app.test_client()
        self.count = len(load_catalog()["roles"])

    def roles(self, **params):
        return self.client.get("/api/roles", query_string=params).get_json()

    def role_named(self, name, **params):
        return next(r for r in self.roles(**params)["roles"] if r["name"] == name)

    def test_catalog_is_seeded_once(self):
        body = self.roles()
        self.assertEqual(body["active_count"], self.count)
        ai = self.role_named("AI Engineer")
        self.assertEqual(ai["department"], "AI & Machine Learning")
        self.assertIn("Gen AI Engineer", ai["titles"])
        self.assertIn("ML Engineer", ai["related"])  # related roles come back as names
        with self.app.app_context():
            self.assertEqual(seed_roles(), 0)
            self.assertEqual(Role.query.count(), self.count)

    def test_seeding_keeps_edits_and_archives(self):
        role = self.role_named("Java Developer")
        self.client.patch(f"/api/roles/{role['id']}", json={"titles": ["Spring Developer"]})
        go = self.role_named("Go Developer")
        self.client.post(f"/api/roles/{go['id']}/archive")
        with self.app.app_context():
            self.assertEqual(seed_roles(), 0)
        self.assertEqual(self.role_named("Java Developer")["titles"], ["Spring Developer"])
        self.assertNotIn("Go Developer", [r["name"] for r in self.roles()["roles"]])

    def test_seeding_adds_only_missing_catalog_roles(self):
        with self.app.app_context():
            Role.query.filter_by(catalog_key="rust-developer").delete()
            db.session.commit()
            self.assertEqual(seed_roles(), 1)

    def test_create_and_update_role(self):
        response = self.client.post("/api/roles", json={
            "name": "  Agentic   Workflow Engineer ",
            "department": "AI & Machine Learning",
            "titles": ["Agent Engineer", "agent engineer", "Agentic Workflow Engineer", " "],
            "keywords": ["Agents", "agents"],
        })
        self.assertEqual(response.status_code, 201)
        role = response.get_json()
        self.assertEqual(role["name"], "Agentic Workflow Engineer")
        self.assertEqual(role["titles"], ["Agent Engineer"])  # de-duplicated, no own name
        self.assertEqual(role["keywords"], ["agents"])
        self.assertIsNone(role["catalog_key"])

        updated = self.client.patch(f"/api/roles/{role['id']}", json={
            "department": "Other Tech", "titles": ["Agent Engineer", "AI Workflow Engineer"],
        }).get_json()
        self.assertEqual(updated["department"], "Other Tech")
        self.assertEqual(updated["titles"], ["Agent Engineer", "AI Workflow Engineer"])
        self.assertEqual(self.roles()["active_count"], self.count + 1)

    def test_duplicate_names_are_refused_case_insensitively(self):
        response = self.client.post("/api/roles", json={
            "name": "java  DEVELOPER", "department": "Backend Development",
        })
        self.assertEqual(response.status_code, 400)
        self.assertIn("Java Developer is already", response.get_json()["error"])
        other = self.role_named("Python Developer")
        clash = self.client.patch(f"/api/roles/{other['id']}", json={"name": "java developer"})
        self.assertEqual(clash.status_code, 400)

    def test_invalid_roles_are_refused(self):
        cases = [
            {"department": "Data"},
            {"name": "X", "department": ""},
            {"name": "X", "department": "Data", "titles": "not a list"},
            {"name": "X", "department": "Data", "titles": [f"T{i}" for i in range(11)]},
            {"name": "X" * 101, "department": "Data"},
        ]
        for payload in cases:
            with self.subTest(payload=payload):
                self.assertEqual(self.client.post("/api/roles", json=payload).status_code, 400)
        self.assertEqual(self.client.patch("/api/roles/nope", json={}).status_code, 404)

    def test_archive_and_restore(self):
        role = self.role_named("Rust Developer")
        archived = self.client.post(f"/api/roles/{role['id']}/archive").get_json()
        self.assertTrue(archived["archived"])
        body = self.roles()
        self.assertNotIn("Rust Developer", [r["name"] for r in body["roles"]])
        self.assertEqual(body["archived_count"], 1)
        self.assertIn("Rust Developer", [
            r["name"] for r in self.roles(include_archived="1")["roles"]
        ])
        # An archived role is not offered as a related title either.
        backend = self.role_named("Backend Developer")
        self.assertNotIn("Rust Developer", backend["related"])
        restored = self.client.post(f"/api/roles/{role['id']}/restore").get_json()
        self.assertFalse(restored["archived"])
        self.assertEqual(self.client.post("/api/roles/nope/archive").status_code, 404)

    def test_suggest_titles(self):
        with patch("app.routes.suggest_titles", return_value=["Gen AI Engineer"]) as suggest:
            response = self.client.post("/api/roles/suggest", json={"name": " AI  Engineer "})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json(), {"name": "AI Engineer", "titles": ["Gen AI Engineer"]})
        suggest.assert_called_once()

        self.assertEqual(self.client.post("/api/roles/suggest", json={}).status_code, 400)
        with patch("app.routes.suggest_titles", side_effect=GeminiServiceError("quota")):
            failed = self.client.post("/api/roles/suggest", json={"name": "AI Engineer"})
        self.assertEqual(failed.status_code, 502)
        self.assertEqual(failed.get_json()["error"], "quota")


class SuggestTitlesTests(unittest.TestCase):
    def test_cleans_gemini_titles(self):
        from app.services import gemini

        class Response:
            text = '{"titles": ["Gen AI Engineer", "gen ai engineer", "AI Engineer", " LLM  Engineer "]}'

        with patch.dict(os.environ, {"GEMINI_API_KEY": "key"}), patch(
            "app.services.gemini.genai.Client"
        ) as client:
            client.return_value.models.generate_content.return_value = Response()
            titles = gemini.suggest_titles("AI Engineer")
        self.assertEqual(titles, ["Gen AI Engineer", "LLM Engineer"])


if __name__ == "__main__":
    unittest.main()

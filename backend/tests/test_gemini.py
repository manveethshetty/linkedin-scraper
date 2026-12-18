import json
import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.gemini import GeminiServiceError, assess_role_match, screen_for_role


class GeminiAssessmentTests(unittest.TestCase):
    def test_retries_invalid_json_schema_response(self):
        candidate = {
            "about": "Backend engineer",
            "headline": "Software Engineer",
            "current_role": "Software Engineer",
            "current_company": "Example Co",
            "total_experience_years": 4,
            "work_location": "Mangaluru",
            "skills": ["Python"],
            "employment_history": [],
        }
        valid_result = {
            "score": 82,
            "ai_summary": "Relevant backend experience.",
            "strengths": ["Four years of Python backend work."],
            "concerns": [],
            "selection_reason": "Strong backend match.",
            "timeline_json": [],
        }
        with patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}):
            with patch("app.services.gemini.genai.Client") as client_factory:
                client_factory.return_value.models.generate_content.side_effect = [
                    SimpleNamespace(text=json.dumps({"score": 82})),
                    SimpleNamespace(text=json.dumps(valid_result)),
                ]
                assessment = assess_role_match("Backend Engineer", candidate)

        self.assertEqual(assessment["score"], 82)
        self.assertEqual(assessment["role_match"], 82)
        self.assertEqual(
            assessment["ai_summary"], "Relevant backend experience."
        )
        self.assertEqual(
            assessment["strengths"], ["Four years of Python backend work."]
        )
        self.assertEqual(assessment["selection_reason"], "Strong backend match.")
        self.assertEqual(
            client_factory.return_value.models.generate_content.call_count, 2
        )


    def test_api_error_message_includes_googles_reason(self):
        class ClientError(Exception):
            code = 404
            message = "This model models/old-model is no longer available to new users."

        client = SimpleNamespace(models=SimpleNamespace(
            generate_content=lambda **kwargs: (_ for _ in ()).throw(ClientError())
        ))
        with patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}), patch(
            "app.services.gemini.genai.Client", return_value=client
        ):
            with self.assertRaises(GeminiServiceError) as raised:
                assess_role_match("Data Analyst", {
                    "about": "x", "headline": "", "current_role": "", "current_company": "",
                    "total_experience_years": 1, "work_location": "Udupi",
                    "skills": [], "employment_history": [],
                })
        self.assertEqual(
            str(raised.exception),
            "Gemini assessment failed (ClientError 404: This model models/old-model "
            "is no longer available to new users.).",
        )


    def test_rate_limits_are_retried_after_a_wait(self):
        class ClientError(Exception):
            code = 429
            message = "Resource has been exhausted (e.g. check quota)."

        valid = {"score": 70, "ai_summary": "Fits.", "strengths": [], "concerns": [],
                 "selection_reason": "Fits.", "timeline_json": []}
        candidate = {"about": "x", "headline": "", "current_role": "", "current_company": "",
                     "total_experience_years": 1, "work_location": "Udupi",
                     "skills": [], "employment_history": []}
        with patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}), patch(
            "app.services.gemini.genai.Client"
        ) as client_factory, patch("app.services.gemini.time.sleep") as sleep:
            client_factory.return_value.models.generate_content.side_effect = [
                ClientError(), ClientError(), SimpleNamespace(text=json.dumps(valid)),
            ]
            self.assertEqual(assess_role_match("Data Analyst", candidate)["score"], 70)
        self.assertEqual([call.args[0] for call in sleep.call_args_list], [10, 30])

    def test_rate_limit_that_persists_still_fails(self):
        class ClientError(Exception):
            code = 429
            message = "quota"

        with patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}), patch(
            "app.services.gemini.genai.Client"
        ) as client_factory, patch("app.services.gemini.time.sleep") as sleep:
            client_factory.return_value.models.generate_content.side_effect = ClientError()
            with self.assertRaises(GeminiServiceError):
                assess_role_match("Data Analyst", {
                    "about": "x", "headline": "", "current_role": "", "current_company": "",
                    "total_experience_years": 1, "work_location": "Udupi",
                    "skills": [], "employment_history": [],
                })
        self.assertEqual(sleep.call_count, 3)


    def test_shortlist_sends_titles_only_and_drops_unknown_ids(self):
        people = [
            {"current_role": "AI Engineer", "past_titles": ["Data Scientist"]},
            {"current_role": "QA Engineer", "past_titles": []},
        ]
        with patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}), patch(
            "app.services.gemini.genai.Client"
        ) as client_factory:
            generate = client_factory.return_value.models.generate_content
            generate.side_effect = [
                SimpleNamespace(text="not json"),
                SimpleNamespace(text=json.dumps({"relevant_ids": [0, 7]})),
            ]
            self.assertEqual(screen_for_role("ML Engineer", people), {0})
        self.assertEqual(generate.call_count, 2)
        prompt = generate.call_args.kwargs["contents"]
        sent = json.loads(prompt.split("People:\n", 1)[1])
        self.assertEqual(sent, [
            {"id": 0, "current_title": "AI Engineer", "past_titles": ["Data Scientist"]},
            {"id": 1, "current_title": "QA Engineer", "past_titles": []},
        ])

    def test_empty_shortlist_makes_no_call(self):
        with patch("app.services.gemini.genai.Client") as client_factory:
            self.assertEqual(screen_for_role("ML Engineer", []), set())
        client_factory.assert_not_called()


if __name__ == "__main__":
    unittest.main()

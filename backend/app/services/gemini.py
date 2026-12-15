import json
import os

from google import genai
from google.genai import types
from jsonschema import ValidationError, validate


# Google retires older models for new keys (gemini-2.5-flash returned 404);
# GEMINI_MODEL in .env overrides this.
DEFAULT_MODEL = "gemini-3.5-flash"


def _describe(error):
    """Error type plus Google's own reason, e.g. "ClientError 404: model … no longer available"."""
    code = getattr(error, "code", None)
    reason = getattr(error, "message", None) or ""
    label = type(error).__name__ + (f" {code}" if code else "")
    reason = " ".join(str(reason).split())[:300]
    return f"{label}: {reason}" if reason else label


class GeminiServiceError(Exception):
    pass


ASSESSMENT_SCHEMA = {
    "type": "object",
    "properties": {
        "score": {"type": "integer", "minimum": 0, "maximum": 100},
        "ai_summary": {"type": "string"},
        "strengths": {"type": "array", "items": {"type": "string"}, "maxItems": 5},
        "concerns": {"type": "array", "items": {"type": "string"}, "maxItems": 5},
        "selection_reason": {"type": "string"},
        "timeline_json": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "company": {"type": ["string", "null"]},
                    "role": {"type": ["string", "null"]},
                    "start_date": {"type": ["string", "null"]},
                    "end_date": {"type": ["string", "null"]},
                    "duration": {"type": ["string", "null"]},
                    "description": {"type": ["string", "null"]},
                },
                "required": [
                    "company",
                    "role",
                    "start_date",
                    "end_date",
                    "duration",
                    "description",
                ],
                "additionalProperties": False,
            },
        },
    },
    "required": [
        "score",
        "ai_summary",
        "strengths",
        "concerns",
        "selection_reason",
        "timeline_json",
    ],
    "additionalProperties": False,
}


def assess_role_match(technical_role, candidate):
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise GeminiServiceError("Set GEMINI_API_KEY in the project .env file.")

    supplied_candidate_data = {
        "about": candidate["about"],
        "headline": candidate.get("headline"),
        "current_role": candidate["current_role"],
        "current_company": candidate["current_company"],
        "total_experience_years": candidate["total_experience_years"],
        "work_location": candidate["work_location"],
        "skills": candidate.get("skills", []),
        "employment_history": candidate["employment_history"],
    }
    prompt = (
        "Assess a candidate for the requested technical role using only the "
        "candidate data below. Use only evidence present in that data. Do not "
        "infer or invent employers, skills, dates, achievements, or other facts. "
        "Return only JSON matching the supplied schema. timeline_json must retain "
        "the supplied work-history facts and use null for missing values. The "
        "score (0-100) must reflect role-relevant evidence. ai_summary is two or "
        "three sentences on fit for the role. strengths and concerns are up to "
        "five short points each, citing evidence from the data; concerns include "
        "gaps such as missing skills or experience. selection_reason is one "
        "sentence a recruiter can act on.\n\n"
        f"Requested technical role:\n{technical_role}\n\n"
        "Supplied candidate data:\n"
        f"{json.dumps(supplied_candidate_data, ensure_ascii=False)}"
    )

    try:
        client = genai.Client(api_key=api_key)
    except Exception as error:
        raise GeminiServiceError(
            f"Gemini client initialization failed ({type(error).__name__})."
        ) from error
    last_validation_error = None
    for _ in range(2):
        try:
            response = client.models.generate_content(
                model=os.getenv("GEMINI_MODEL", DEFAULT_MODEL),
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_json_schema=ASSESSMENT_SCHEMA,
                    temperature=0.1,
                ),
            )
            result = json.loads(response.text or "")
            validate(instance=result, schema=ASSESSMENT_SCHEMA)
            return {
                "score": result["score"],
                "role_match": result["score"],
                "ai_summary": result["ai_summary"],
                "summary": result["ai_summary"],
                "timeline_json": result["timeline_json"],
                "strengths": result["strengths"],
                "concerns": result["concerns"],
                "selection_reason": result["selection_reason"],
            }
        except (json.JSONDecodeError, ValidationError, TypeError) as error:
            last_validation_error = error
        except Exception as error:
            raise GeminiServiceError(
                f"Gemini assessment failed ({_describe(error)})."
            ) from error

    raise GeminiServiceError(
        "Gemini returned invalid assessment JSON after 2 attempts."
    ) from last_validation_error

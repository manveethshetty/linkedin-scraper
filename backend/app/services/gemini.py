import json
import os
import time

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


# Rate limits (429) and brief outages (5xx) usually clear within a minute;
# waiting is far cheaper than failing a run whose profiles were already paid
# for. Other errors (bad key, retired model) fail at once.
TRANSIENT_CODES = {429, 500, 502, 503, 504}
RETRY_WAITS_SECONDS = (10, 30, 60)


def _is_transient(error):
    code = getattr(error, "code", None)
    if code in TRANSIENT_CODES:
        return True
    text = str(error)
    return "RESOURCE_EXHAUSTED" in text or "UNAVAILABLE" in text


def _generate(client, **request):
    for wait in (*RETRY_WAITS_SECONDS, None):
        try:
            return client.models.generate_content(**request)
        except Exception as error:
            if wait is None or not _is_transient(error):
                raise
            time.sleep(wait)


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
            response = _generate(
                client,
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


SCREENING_SCHEMA = {
    "type": "object",
    "properties": {
        "relevant_ids": {"type": "array", "items": {"type": "integer"}},
    },
    "required": ["relevant_ids"],
    "additionalProperties": False,
}


def screen_for_role(technical_role, people):
    """Quick shortlist: which people's job titles fit the role or a closely
    related field. people is a list of {"current_role", "past_titles"}; the
    result is the set of their indexes judged relevant. Only titles are sent:
    no names or other profile data."""
    if not people:
        return set()
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise GeminiServiceError("Set GEMINI_API_KEY in the project .env file.")
    listed = [
        {
            "id": index,
            "current_title": person.get("current_role"),
            "past_titles": list(person.get("past_titles") or [])[:6],
        }
        for index, person in enumerate(people)
    ]
    prompt = (
        "You shortlist people for a recruiter using only their job titles. For "
        "each person, decide whether their career is in the same field as the "
        "requested role or a closely related one, so they could plausibly fit "
        "it. Related fields count: for an ML Engineer role, AI Engineer, GenAI "
        "Engineer, Data Scientist and Deep Learning Engineer are relevant. A "
        "different discipline is not, even if the titles share words like "
        "'engineer' or 'developer': for an ML Engineer role, QA or test "
        "engineers, sales, HR and support staff are not relevant. Seniority "
        "does not matter. A past title in the field counts. When unsure, "
        "include the person. Return only JSON with relevant_ids: the ids of "
        "the relevant people.\n\n"
        f"Requested role:\n{technical_role}\n\n"
        f"People:\n{json.dumps(listed, ensure_ascii=False)}"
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
            response = _generate(
                client,
                model=os.getenv("GEMINI_MODEL", DEFAULT_MODEL),
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_json_schema=SCREENING_SCHEMA,
                    temperature=0,
                ),
            )
            result = json.loads(response.text or "")
            validate(instance=result, schema=SCREENING_SCHEMA)
            return {i for i in result["relevant_ids"] if 0 <= i < len(people)}
        except (json.JSONDecodeError, ValidationError, TypeError) as error:
            last_validation_error = error
        except Exception as error:
            raise GeminiServiceError(
                f"Gemini shortlist failed ({_describe(error)})."
            ) from error
    raise GeminiServiceError(
        "Gemini returned an invalid shortlist after 2 attempts."
    ) from last_validation_error


TITLE_SUGGESTION_SCHEMA = {
    "type": "object",
    "properties": {
        "titles": {"type": "array", "items": {"type": "string"}, "maxItems": 10},
    },
    "required": ["titles"],
    "additionalProperties": False,
}


def suggest_titles(role):
    """Up to 10 LinkedIn job titles people in the same role use, for the Role
    Master's "Suggest related titles". Only the role name is sent."""
    role = " ".join(str(role or "").split())
    if not role:
        raise GeminiServiceError("Enter a role first.")
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise GeminiServiceError("Set GEMINI_API_KEY in the project .env file.")
    prompt = (
        "A recruiter in India is searching LinkedIn by current job title. List "
        "up to 10 other job titles that people doing the same job, or a very "
        "closely related job in the same field, actually write on LinkedIn India. "
        "For 'AI Engineer': Gen AI Engineer, Agentic AI Engineer, LLM Engineer. "
        "Rules: same field only (never a different discipline that shares a "
        "word, such as test engineers for a developer role); no seniority words "
        "(Senior, Lead, Junior, Intern, Trainee, Head); no company names; no "
        "titles broad enough to match other industries; do not repeat the role "
        "itself. Return only JSON with titles.\n\n"
        f"Role:\n{role[:100]}"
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
            response = _generate(
                client,
                model=os.getenv("GEMINI_MODEL", DEFAULT_MODEL),
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_json_schema=TITLE_SUGGESTION_SCHEMA,
                    temperature=0.2,
                ),
            )
            result = json.loads(response.text or "")
            validate(instance=result, schema=TITLE_SUGGESTION_SCHEMA)
            seen = {role.casefold()}
            titles = []
            for title in result["titles"]:
                title = " ".join(title.split())[:100]
                if title and title.casefold() not in seen:
                    seen.add(title.casefold())
                    titles.append(title)
            return titles[:10]
        except (json.JSONDecodeError, ValidationError, TypeError) as error:
            last_validation_error = error
        except Exception as error:
            raise GeminiServiceError(
                f"Gemini title suggestions failed ({_describe(error)})."
            ) from error
    raise GeminiServiceError(
        "Gemini returned invalid title suggestions after 2 attempts."
    ) from last_validation_error

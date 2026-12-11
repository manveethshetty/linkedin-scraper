import json
import os

from google import genai
from google.genai import types


class GeminiServiceError(Exception):
    pass


def assess_role_match(technical_role, candidate):
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise GeminiServiceError("Set GEMINI_API_KEY in the project .env file.")

    supplied_candidate_data = {
        "name": candidate["name"],
        "about": candidate["about"],
        "current_role": candidate["current_role"],
        "current_company": candidate["current_company"],
        "total_experience_years": candidate["total_experience_years"],
        "work_location": candidate["work_location"],
        "employment_history": candidate["employment_history"],
    }
    prompt = (
        "Assess a candidate for the requested technical role using only the "
        "candidate data below. Do not infer or invent employers, skills, dates, "
        "achievements, or other facts. If evidence is absent, leave the relevant "
        "list empty and state uncertainty in concerns. Return only JSON with "
        "exactly these fields: role_match (integer 0-100), strengths (array of "
        "strings), concerns (array of strings), selection_reason (short string), "
        "summary (short string). The score must reflect evidence in current role "
        "and employment history.\n\n"
        f"Requested technical role:\n{technical_role}\n\n"
        "Supplied candidate data:\n"
        f"{json.dumps(supplied_candidate_data, ensure_ascii=False)}"
    )

    try:
        client = genai.Client(api_key=api_key)
        response = client.models.generate_content(
            model=os.getenv("GEMINI_MODEL", "gemini-2.5-flash"),
            contents=prompt,
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                temperature=0.1,
            ),
        )
        result = json.loads(response.text or "")
    except Exception as error:
        raise GeminiServiceError(
            f"Gemini assessment failed ({type(error).__name__})."
        ) from error

    if not isinstance(result, dict):
        raise GeminiServiceError("Gemini returned an invalid assessment object.")

    role_match = result.get("role_match")
    if (
        isinstance(role_match, bool)
        or not isinstance(role_match, (int, float))
        or not 0 <= role_match <= 100
    ):
        raise GeminiServiceError("Gemini returned an invalid role_match score.")

    normalized = {"role_match": round(role_match)}
    for key in ("strengths", "concerns"):
        value = result.get(key)
        if not isinstance(value, list) or not all(
            isinstance(item, str) for item in value
        ):
            raise GeminiServiceError(f"Gemini returned invalid {key}.")
        normalized[key] = value

    for key in ("selection_reason", "summary"):
        value = result.get(key)
        if not isinstance(value, str):
            raise GeminiServiceError(f"Gemini returned invalid {key}.")
        normalized[key] = value

    return normalized

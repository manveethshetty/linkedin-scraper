# AGENT.md

## Project overview

This repository is a full-stack recruiting application:

- `frontend/` is a React 19 + Vite application for search criteria and the candidate dashboard.
- `backend/` contains the Flask API, SQLAlchemy models, and candidate/search services.
- Candidates come from people-data APIs that use no LinkedIn account of ours (`backend/app/services/api_source.py`: Apify, with the LinkedIn Master API on RapidAPI as backup). The old Playwright scraper and the n8n workflows were removed; both are in git history.
- The workflow is: frontend search form (criteria plus the number of profiles to fetch) -> `POST /api/search` queues a run -> background worker -> API source -> PostgreSQL -> Gemini assessment per role -> PostgreSQL update -> frontend results and Candidates list.
- Generated data, browser state, virtual environments, and frontend build output are local artifacts and must not be committed.

## Working conventions

- Make focused changes and follow the existing module boundaries.
- Keep API request validation and candidate normalization in `backend/app/services/search.py`.
- Keep HTTP handling and status codes in `backend/app/routes.py`.
- Keep SQLAlchemy schema changes in `backend/app/models.py` and initialize/migrate them consistently with `create_app()` in `backend/app/__init__.py`.
- Keep React pages in `frontend/src/pages/` and shared application wiring in `frontend/src/`.
- Preserve JSON field names and API response shapes unless the task explicitly changes the contract.
- Do not commit `.env`, `auth/`, `output/`, database files, credentials, session state, screenshots, or generated builds.
- Never log or expose API keys, LinkedIn credentials, internal bearer tokens, or database credentials.
- Store only job-relevant candidate information. Retain the source URL and consent/source metadata, and support deletion of a candidate's stored data on request.

## Environment and setup

Python dependencies:

```powershell
python -m pip install -r requirements.txt
```

Frontend dependencies:

```powershell
cd frontend
npm install
npm run dev
```

Copy `.env.example` to `.env` and configure at least `DATABASE_URL`. External integrations also require the relevant settings:

- `GEMINI_API_KEY` and `GEMINI_MODEL`
- `APIFY_API_TOKEN` and `RAPIDAPI_KEY`
- `INTERNAL_API_TOKEN` (privacy deletion route)
- `FRONTEND_ORIGIN`
- `VITE_API_BASE_URL`

Use the existing `TESTING` and SQLite configuration pattern for Flask tests; do not require a real PostgreSQL database in unit tests.
When deploying schema changes to an existing PostgreSQL database, apply the SQL migration in `backend/migrations/` before running the updated backend. `db.create_all()` does not alter existing tables.

## Running the application

Backend:

```powershell
cd backend
python run.py
```

The backend listens on `127.0.0.1:5000`.

Frontend:

```powershell
cd frontend
npm run dev
```

The frontend expects Vite at port 5173 and communicates with the backend through `/api` or `VITE_API_BASE_URL`.

## Testing

Run the backend tests from the repository root:

```powershell
python -m unittest discover -s backend/tests -v
```

Run the frontend production build after React changes:

```powershell
cd frontend
npm run build
```

Tests use `unittest` and `unittest.mock.patch`. Prefer targeted tests under `backend/tests/` and patch external services, candidate-source calls, Gemini calls, network access, and database-sensitive behavior.

## Implementation guidelines

- Treat the normalized profile URL as the candidate's unique identity. Check PostgreSQL for an existing profile URL before fetching any profile; skip duplicates without making a profile request.
- Use normalized, absolute HTTPS LinkedIn profile URLs when the source is LinkedIn.
- Each search fetches at most the number of new profiles the recruiter enters on the search form (`profiles_to_fetch`, 1-500, required). There is no daily cap; never add a hidden default count.
- A search's LinkedIn titles are `search_titles`: the role first, then related titles the recruiter ticked from the Role Master (`roles` table, seeded from `backend/app/data/role_catalog.json`). They go to Apify as one combined `currentJobTitles` search. Gemini still scores against the role alone, so scores stay comparable. Keep catalog titles free of seniority words and of titles broad enough to match other industries.
- Obtain candidate information from candidate profile URLs. Extract from structured fields, DOM structure, or API JSON; do not rely on visually rendered text, screenshots, or OCR.
- Validate and normalize external records before database writes or response serialization.
- Upsert raw profile records in PostgreSQL using the unique profile URL. Persist each successfully processed candidate immediately so a crash does not lose completed work.
- Append a daily CSV backup with one row per candidate and exactly these columns: `Name`, `Headline`, `Location`, `Profile_URL`, `About`, `Current_Company`, `Current_Role`, `Full_Experience_Chain`, `All_Skills`.
- Preserve grouped roles at the same company when building `Full_Experience_Chain`; do not flatten away role or date details.
- Persist a candidate's consent/source field with the record and honor deletion requests across the database and generated candidate files/backups where applicable.
- Send candidate data to Gemini only for job-relevant assessment. Require structured JSON containing `score`, `ai_summary`, and `timeline_json`; validate every response against the JSON schema before updating PostgreSQL, and retry invalid responses using a bounded retry policy. Do not save an invalid assessment as successful.
- Preserve the existing candidate scoring formula unless explicitly asked to change it:
  - role match: 50%
  - experience match: 35%
  - location match: 15%
- Keep all candidate and search writes in SQLAlchemy transactions; roll back on application-level failures.
- Protect `/api/internal/*` routes with constant-time bearer token comparison.
- Avoid live LinkedIn or Gemini calls in tests.
- Preserve incremental progress behavior in ingestion code (the saved search-page position), including across restart and retry.
- Do not add `VITE_*` environment variables containing secrets.
- Add or update tests for behavior changes and run the smallest relevant test command before broader validation.

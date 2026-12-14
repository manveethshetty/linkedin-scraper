# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

`AGENT.md` holds the project's full working conventions and data-handling rules. Read it before changing ingestion, scoring, persistence, or privacy behavior. This file is the condensed version plus the architecture that spans several files.

## Commands

Windows / PowerShell project. Run commands from the repository root unless noted.

```powershell
.\install.ps1                                   # pip install -r requirements.txt + npm ci in frontend/
python -m playwright install                    # browsers for the scraper (one time)

cd backend; python run.py                       # Flask API on 127.0.0.1:5000 (needs DATABASE_URL in root .env)
cd frontend; npm run dev                        # Vite on :5173, proxies /api -> 127.0.0.1:5000
cd frontend; npm run build                      # only frontend check (no linter or JS tests)

python -m unittest discover -s backend/tests -v                         # all backend tests
python -m unittest discover -s backend/tests -p test_search.py -v       # one file
python -m unittest discover -s backend/tests -k test_normalizes_linkedin_profile_url   # one test

python search.py '{"technical_role":"Data Analyst","minimum_experience":2,"work_location":"Mangaluru"}'  # real LinkedIn scrape
python offline_scraper_demo.py [--role X --location Udupi --experience 3 --visible --full-pace]       # end-to-end scraper check against 150 synthetic profiles, no network
python offline_demo_app.py                      # browser UI for the offline demo at 127.0.0.1:8765
```

`offline_scraper_demo.py` is the closest thing to an integration test for `search.py`: it routes all Playwright traffic to generated HTML, patches `login`, `OUTPUT_DIR`, and `time.sleep`, then asserts the daily cap, mid-run break, grouped roles, and output files. Run it after changing scraper parsing or pacing.

## Architecture

Request flow: React form → (optional n8n webhook) → Flask `POST /api/search` or `/api/internal/search` → `services/search.py` → `services/candidate_source.py` → `services/linkedin_scraper.py` **runs `search.py` as a subprocess** → candidates upserted in PostgreSQL → each candidate assessed by Gemini → `SearchCandidate` rows with scores → frontend dashboard.

### Two halves joined by a subprocess

- **Root-level scraper (`search.py`, `login.py`)**: a standalone Playwright script, not part of the Flask package. Arguments are `argv[1]` = criteria JSON and `argv[2]` = JSON list of profile URLs already in PostgreSQL. It writes logs to **stderr** and exactly one JSON object `{"candidates": [...], "known_profile_urls": [...]}` to **stdout**, which the backend parses. Never print anything else to stdout in `search.py`. The subprocess timeout is 20 minutes because a CAPTCHA can pause the run for manual verification. `login.py` saves the browser session in `auth/state.json`.
- **Flask backend (`backend/app/`)**: an app factory in `__init__.py` loads the **root** `.env` and calls `db.create_all()`. That does not alter existing tables, so schema changes to existing tables also need a SQL file in `backend/migrations/`, applied by hand.

### Scraper state and rate limits (`search.py`)

All state lives in `output/` and is written atomically (temp file, then rename) after every profile, so a crash or restart resumes where it stopped:
- `scrape-daily-limit.json`: profiles visited today across all searches. `DAILY_PROFILE_LIMIT = 50`, and a 30–60 s break happens once after `MID_RUN_BREAK_AFTER = 24`.
- `<role>-<location>-progress.json`: per-criteria attempted, completed, and known URLs plus collected candidates.
- `<role>-<location>-all.csv`, `-<N>yrs.csv`, `.json`, and the append-only `candidate-backup-YYYY-MM-DD.csv` with the fixed 9-column `CSV_FIELDS` schema.
Profiles whose normalized URL is already in the database are skipped before any visit. Pacing (`profile_cooldown_seconds`, `pause_for_detail_action`) is intentional; tests and the demo patch `time.sleep` and do not remove it.

### Backend services (`backend/app/services/`)

- `search.py`: request validation (`work_location` ∈ `Mangaluru` | `Udupi` | `Both`), candidate normalization, `normalize_source_url` (the candidate's identity key, unique column `Candidate.normalized_source_url`), and scoring. The final score is `role_match*0.50 + experience_match*0.35 + location_match*0.15`, where `role_match` is Gemini's score and experience and location are 0 or 100. `Search` rows are deduplicated by a SHA-256 hash of the criteria. Re-running a search replaces its `SearchCandidate` rows.
- `gemini.py`: structured-JSON assessment validated with `jsonschema` against `ASSESSMENT_SCHEMA` (`score`, `ai_summary`, `timeline_json`), at most 2 attempts, raises `GeminiServiceError` on failure.
- `privacy.py`: `remove_candidate_artifacts` removes a candidate from every JSON or CSV in `output/`. It is used by `DELETE /api/internal/candidates/<id>`.
- `search.py` (scraper) and `backend/app/services/search.py` (backend) each have their own `normalize_source_url`. Keep the two consistent.

### Routes and auth

`backend/app/routes.py` owns HTTP status mapping. Source, Gemini, and data errors return 502 after a rollback. `/api/internal/*` routes (`search`, `daily-search`, `DELETE candidates/<id>`) require `Authorization: Bearer $INTERNAL_API_TOKEN`, compared with `hmac.compare_digest`. n8n workflows in `n8n/` call these routes. Searches go through n8n when `VITE_N8N_SEARCH_WEBHOOK_URL` is set; otherwise the frontend posts straight to `/api/search` (`frontend/src/api.js`).

### Frontend

React 19 + react-router: `SearchPage` (`/`), `SearchResults` (`/search/:searchId`), `CandidateDetails` (`/candidates/:candidateId`). `vite.config.js` sets `envDir: '..'`, so `VITE_*` variables come from the root `.env`. They are public and must never hold secrets.

## Testing conventions

- Backend tests use `unittest` with `create_app({"TESTING": True, "SQLALCHEMY_DATABASE_URI": "sqlite://"})`. Set `DATABASE_URL` and the other env vars by patching `os.environ`. Never require PostgreSQL, LinkedIn, or Gemini.
- Patch at the import site, for example `app.services.search.search_candidates`, `app.services.search.assess_role_match`, `app.services.gemini.genai.Client`, or `app.routes.remove_candidate_artifacts`.
- `test_scraper_progress.py` imports the root `search.py` by putting the project root on `sys.path`, and redirects `search.OUTPUT_DIR` to a temp directory.

## Rules that are easy to break

- Keep JSON field names and API response shapes stable. The frontend and n8n workflows depend on them.
- `Full_Experience_Chain` and `employment_history` must keep grouped roles at the same company. Do not flatten roles or drop their dates.
- Extract profile data from DOM structure and fields, never from screenshots or OCR.
- Never commit `.env`, `auth/`, `output/`, `frontend/dist/`, or any other generated or browser-state data.

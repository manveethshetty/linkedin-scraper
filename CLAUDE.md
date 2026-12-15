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

python search.py '{"technical_role":"Data Analyst","minimum_experience":2,"work_location":"Mangaluru"}'  # real LinkedIn scrape (manual run; the backend uses --stdin)
python offline_scraper_demo.py [--role X --location Udupi --experience 3 --visible --full-pace]       # end-to-end scraper check against 150 synthetic profiles, no network
python offline_demo_app.py                      # browser UI for the offline demo at 127.0.0.1:8765
```

`offline_scraper_demo.py` is the closest thing to an integration test for `search.py`: it routes all Playwright traffic to generated HTML, patches `login`, `OUTPUT_DIR`, and `time.sleep`, then asserts the daily cap, mid-run break, grouped roles, and output files. Run it after changing scraper parsing or pacing.

## Architecture

Request flow: React form → (optional n8n webhook) → Flask `POST /api/search` or `/api/internal/search` **queues a `SearchRun` and returns 202** → a single background worker (`services/runs.py`) calls `services/search.py` → `services/candidate_source.py` → `services/linkedin_scraper.py`, which **runs `search.py` as a subprocess** → candidates upserted in PostgreSQL → each candidate assessed by Gemini → `SearchCandidate` rows with scores. The frontend polls `GET /api/search/<id>/candidates`, whose `run` field carries the status (`queued`, `running`, `completed`, `failed`, `verification_required`) and the scraper's latest log line.

Runs are paced like a person browsing and often take 30+ minutes, which is intended. Never move scraping back into the HTTP request or add short timeouts; the only limit is the `SCRAPER_TIMEOUT_MINUTES` safety net (default 180), after which the scraper's whole process tree, browser included, is killed.

### Two halves joined by a subprocess

- **Root-level scraper (`search.py`, `login.py`)**: a standalone Playwright script, not part of the Flask package. The backend runs `search.py --stdin` and writes one JSON object `{"criteria", "known_profile_urls", "blocked_profile_hashes"}` to stdin; the known-URL list grows without limit, which is why it must never go back on the command line (Windows caps that at about 32,000 characters). Logs go to **stderr**; exactly one JSON object goes to **stdout** via `emit()`. Never print anything else to stdout in `search.py`. Exit codes: `0` with `{"status": "ok", "candidates", "known_profile_urls"}`, `3` with `{"status": "verification_required", "reason", "message"}`, `4` with `{"status": "busy"}`. `scraper_lock()` (an OS file lock on `output/scraper.lock`) allows one scraper per machine. `login.py` saves the browser session in `auth/state.json`.
- **Challenges**: phone verification raises `login.VerificationRequired` and ends the whole run at once, without touching the form. A CAPTCHA waits up to 20 minutes for a person to solve it in the visible browser, then ends the run the same way. A run that ends in `verification_required` fails any queued runs, and `/api/internal/daily-search` returns 409 until someone starts a search from the frontend. `is_captcha` and `is_phone_verification` only check structural markers on profile, search and feed pages (`CONTENT_PATH_PREFIXES`) because member-written text there produces false positives.
- **Profile failures**: a Playwright error on one profile is logged and skipped. After `MAX_CONSECUTIVE_PROFILE_FAILURES` (3) in a row the run stops, because that usually means a logout or a layout change.
- **Flask backend (`backend/app/`)**: an app factory in `__init__.py` loads the **root** `.env` and calls `db.create_all()`. That does not alter existing tables, so schema changes to existing tables also need a SQL file in `backend/migrations/`, applied by hand.

### Scraper state and rate limits (`search.py`)

All state lives in `output/` and is written atomically (temp file, then rename) after every profile, so a crash or restart resumes where it stopped:
- `scrape-daily-limit.json`: profiles visited today across all searches. `DAILY_PROFILE_LIMIT = 50`, and a 30–60 s break happens once after `MID_RUN_BREAK_AFTER = 24`.
- `<role>-<location>-progress.json`: attempted, completed, and known URLs plus collected candidates, keyed by role and location only. Changing the minimum experience does not reset it.
- `<role>-<location>-all.csv`, `-<N>yrs.csv`, `.json`, and the append-only `candidate-backup-YYYY-MM-DD.csv` with the fixed 9-column `CSV_FIELDS` schema.
Profiles whose normalized URL is already in the database are skipped before any visit, and so are profiles whose URL hash is in `blocked_profile_hashes`.

Experience and skills come from `LIST_ITEMS_SCRIPT`, which returns each `<li>` with its own lines and its parent index. In `experience_entries_from_items`, a dated item with no dated descendants is a position; an item with dated descendants is a company group whose first line is the company; undated nested items become the description. A dated line must be short and start with the date. The offline demo's HTML is flatter than LinkedIn's, so `test_list_items_script_on_linkedin_like_markup` covers the nested `span[aria-hidden]` structure. Pacing (`profile_cooldown_seconds`, `pause_for_detail_action`) is intentional; tests and the demo patch `time.sleep` and do not remove it.

### Backend services (`backend/app/services/`)

- `search.py`: request validation (`work_location` ∈ `Mangaluru` | `Udupi` | `Both`), candidate normalization, `normalize_source_url` (the candidate's identity key, unique column `Candidate.normalized_source_url`), and scoring. The final score is `role_match*0.50 + experience_match*0.35 + location_match*0.15`, where `role_match` is Gemini's score and experience and location are 0 or 100. `Search` rows are deduplicated by a SHA-256 hash of the criteria. Each `SearchCandidate` stores an `input_fingerprint` of exactly what Gemini saw; unchanged candidates are not sent again, and each new assessment is committed on its own so a Gemini failure keeps earlier work.
- `runs.py`: the `SearchRun` queue and its single worker thread. `create_app()` marks runs left `queued` or `running` by a previous process as failed.
- `gemini.py`: structured-JSON assessment validated with `jsonschema` against `ASSESSMENT_SCHEMA` (`score`, `ai_summary`, `timeline_json`), at most 2 attempts, raises `GeminiServiceError` on failure.
- `privacy.py`: `remove_candidate_artifacts` removes a candidate from every JSON or CSV in `output/`. `DELETE /api/internal/candidates/<id>` calls it and also adds a `BlockedProfile` (SHA-256 of the normalized URL, no readable data) so the person is never scraped or stored again.
- `search.py` (scraper) and `backend/app/services/search.py` (backend) each have their own `normalize_source_url` and `profile_url_hash`. Keep them consistent; `test_backend_and_scraper_hash_profile_urls_the_same_way` checks this.

### Routes and auth

`backend/app/routes.py` owns HTTP status mapping. Search endpoints return 202 while a run is active; source, Gemini, and data errors are recorded on the `SearchRun`, not returned as HTTP errors. `/api/internal/*` routes (`search`, `daily-search`, `DELETE candidates/<id>`) require `Authorization: Bearer $INTERNAL_API_TOKEN`, compared with `hmac.compare_digest`. n8n workflows in `n8n/` call these routes. Searches go through n8n when `VITE_N8N_SEARCH_WEBHOOK_URL` is set; otherwise the frontend posts straight to `/api/search` (`frontend/src/api.js`).

### Frontend

React 19 + react-router: `SearchPage` (`/`), `SearchResults` (`/search/:searchId`, which polls every 5 s while the run is active and shows the run or verification banner), `CandidateDetails` (`/candidates/:candidateId`). `vite.config.js` sets `envDir: '..'`, so `VITE_*` variables come from the root `.env`. They are public and must never hold secrets.

## Testing conventions

- Backend tests use `unittest` with `create_app({"TESTING": True, "SQLALCHEMY_DATABASE_URI": "sqlite://", "SEARCH_RUNS_INLINE": True})`. `SEARCH_RUNS_INLINE` runs the job inside the request; without it a test starts the real background worker. Set `DATABASE_URL` and the other env vars by patching `os.environ`. Never require PostgreSQL, LinkedIn, or Gemini.
- `test_linkedin_scraper.py` tests the subprocess contract by patching `linkedin_scraper.SCRIPT_PATH` to small stand-in scripts.
- Patch at the import site, for example `app.services.search.search_candidates`, `app.services.search.assess_role_match`, `app.services.gemini.genai.Client`, or `app.routes.remove_candidate_artifacts`.
- `test_scraper_progress.py` imports the root `search.py` by putting the project root on `sys.path`, and redirects `search.OUTPUT_DIR` to a temp directory.

## Rules that are easy to break

- Keep JSON field names and API response shapes stable. The frontend and n8n workflows depend on them.
- `Full_Experience_Chain` and `employment_history` must keep grouped roles at the same company. Do not flatten roles or drop their dates.
- Extract profile data from DOM structure and fields, never from screenshots or OCR.
- Never commit `.env`, `auth/`, `output/`, `frontend/dist/`, or any other generated or browser-state data.

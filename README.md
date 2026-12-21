# TalentScout

AI talent discovery for Mangaluru and Udupi. Name a role. TalentScout then:

1. finds matching professionals on LinkedIn through a people-data API (no LinkedIn login);
2. reads their full profiles (jobs, skills, About);
3. has Gemini score each one for the role.

People are ranked by a match score:

| Part | Weight |
| --- | --- |
| Role fit | 50% |
| Experience | 35% |
| Location | 15% |

## How a search runs

```
React app ──► Flask API ──► background worker
                              │
                              ├─ Discover   Apify searches LinkedIn for the role and city
                              ├─ Fetch      full profiles of new people only (stored and blocked people are skipped)
                              ├─ Assess     Gemini scores role fit for each candidate
                              └─ Store      PostgreSQL: candidates + one score per person per role
```

The results page shows the run live: a percentage, the current stage, counts, and the person being assessed. Most searches finish in 1–3 minutes.

- **Main source:** Apify's `harvestapi` actors.
- **Backup:** the LinkedIn Master API on RapidAPI, used automatically when Apify fails or finds nobody.
- **Limit:** at most 50 new profiles a day.

## Candidate Bank

**Candidate Bank** in the sidebar lists everyone stored in the database, whichever search found them. Filtering uses no Apify or Gemini credit.

- **Filters:** experience range, location, company (current or past), job title or field, role fit, job hopper, current employment, and tags.
- **Tags:** select people and use **Add tag** to group them under a name such as "December 2026".
- **Reject:** marks people as rejected without deleting them. They are hidden on the Bank and on every search's results until you turn on **Show rejected**, and can be restored.

## Project layout

| Path | What it is |
| --- | --- |
| `backend/` | Flask API, search worker, API candidate source, Gemini scoring, tests |
| `backend/migrations/` | SQL to apply by hand, in order, to an existing database |
| `frontend/` | React 19 + Vite app (search, live run tracker, results, candidate profiles) |
| `n8n/` | Workflows for the scheduled daily search and the search webhook |
| `scraper/` | Legacy Playwright scraper. Logs in with a LinkedIn account, so it is opt-in only (`CANDIDATE_SOURCE=linkedin_scraper`) |
| `output/` | Run state and CSV backups (git-ignored) |

## Setup

1. Install the dependencies:

   ```powershell
   .\install.ps1
   ```

2. Copy `.env.example` to `.env` and fill in these settings:
   - `DATABASE_URL`
   - `GEMINI_API_KEY`
   - `APIFY_API_TOKEN`
   - `RAPIDAPI_KEY`, if you use the backup
   - `INTERNAL_API_TOKEN`

3. For an existing database, apply the files in `backend/migrations/` in order. A new database is created on first start.

4. Start the backend and the frontend:

   ```powershell
   cd backend; python run.py          # API on 127.0.0.1:5000
   cd frontend; npm run dev           # app on http://localhost:5173
   ```

## Tests

```powershell
python -m unittest discover -s backend/tests -v
cd frontend; npm run build
```

`CLAUDE.md` describes the architecture in detail. `AGENT.md` holds the data-handling rules.

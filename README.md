# TalentScout

AI talent discovery for Mangaluru and Udupi. Name a role and how many profiles to fetch. TalentScout then:

1. finds matching professionals on LinkedIn through a people-data API (no LinkedIn login);
2. reads their full profiles (jobs, skills, About);
3. has Gemini score each one for the role.

Two scores, labelled everywhere:

- **Role fit** (0–100): how well the person fits the role alone. The Candidates list shows it.
- **Overall match**: role fit combined with experience and location for one search (role, city, minimum years). Search results and the profile show it. A person assessed for several roles has a role switcher on their profile, which opens on their best role fit.

| Part of the overall match | Weight |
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
- **Profiles to fetch:** entered on the search form (1–500, required). A search fetches up to that many *new* people; people already stored are rescored instead. The form shows an estimated Apify cost. There is no daily cap.

## Role Master

**Role Master** in the sidebar is the list of roles recruiters pick on the Search page, so nobody needs to know the technical names. It starts with about 115 IT roles in 17 departments (Backend, Data, QA, DevOps & Cloud, SAP, Salesforce and more), each with the related titles people use on LinkedIn: AI Engineer comes with Gen AI Engineer, Agentic AI Engineer, LLM Engineer and others.

- **Search page:** type a role or a skill ("selenium" finds Automation Test Engineer), pick it, and tick the related titles to search too. One search covers every ticked title, in LinkedIn's own order, at the same cost per page. A role that isn't in the list can still be typed; **Suggest related titles** asks Gemini for titles to tick.
- **Role Master page:** find, add, edit and archive roles. **Suggest with AI** proposes related titles for a role. Archived roles leave the pickers but keep their history.
- The starting list is `backend/app/data/role_catalog.json`, written for this project; [O*NET Job Titles](https://www.onetcenter.org/database.html) (CC BY 4.0) was used only as a cross-check. Roles added or changed in the app are never overwritten by it.

## Candidates and History

**Candidates** in the sidebar lists everyone stored in the database, whichever search found them. Filtering uses no Apify or Gemini credit. **History** lists every saved search.

- **Filters** (filter buttons above the table): experience range, location, company (current or past), job title or field, role fit, job hopper, current employment, and tags.
- **Tags:** select people and use **Add tag** to group them under a name such as "December 2026".
- **Reject:** marks people as rejected without deleting them. They are hidden on the Candidates list and on every search's results, and can be restored. The **Status** filter switches the list between Active, Rejected (only the rejected list, newest first) and All.

## Project layout

| Path | What it is |
| --- | --- |
| `backend/` | Flask API, search worker, API candidate source, Gemini scoring, tests |
| `backend/migrations/` | SQL to apply by hand, in order, to an existing database |
| `frontend/` | React 19 + Vite app (search, history, live run tracker, results, Candidates, profiles) |
| `output/` | Run state and CSV backups (git-ignored) |
| `deploy/` | Production setup for an Ubuntu VPS: gunicorn, nginx, Cloudflare Tunnel, backups |

## Setup

This is the local setup on Windows. For a server, see [deploy/README.md](deploy/README.md).

1. Install the dependencies:

   ```powershell
   .\install.ps1
   ```

2. Copy `.env.example` to `.env` and fill in these settings:
   - `DATABASE_URL`
   - `GEMINI_API_KEY`
   - `APIFY_API_TOKEN`
   - `RAPIDAPI_KEY`, if you use the backup
   - `INTERNAL_API_TOKEN`, for the privacy deletion route

3. For an existing database, apply the files in `backend/migrations/` in order (`008_role_master.sql` adds the Role Master). A new database is created on first start, and the Role Master is filled from the catalog when the backend starts.

4. Start the backend and the frontend:

   ```powershell
   cd backend; python run.py          # API on 127.0.0.1:5000
   cd frontend; npm run dev           # app on http://localhost:5173
   ```

## Deploying to a server

TalentScout runs on a single Ubuntu VPS: nginx serves the built app, gunicorn runs the API, PostgreSQL lives on the same server, and Cloudflare Zero Trust controls who can open it. [deploy/README.md](deploy/README.md) is the complete guide. It covers:
- the one-command installer (`sudo bash install.sh` on a fresh VPS);
- setting up the database by hand, backups and restore;
- every `.env` setting;
- the Cloudflare steps for DevOps;
- updates and troubleshooting.

Work happens on the `dev` branch; the server runs `prod`. Merge `dev` into `prod` to ship a change.

## Tests

```powershell
python -m unittest discover -s backend/tests -v
cd frontend; npm run build
```

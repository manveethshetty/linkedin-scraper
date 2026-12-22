# Deploying TalentScout on a VPS

This guide moves TalentScout from a developer laptop onto one Ubuntu server, with its PostgreSQL database on that same server. It covers everything from an empty VPS to a working app behind Cloudflare Zero Trust, plus updates, backups and troubleshooting.

**Branches.** Work happens on `dev`. The server runs `prod`: `install.sh` clones it and `update.sh` pulls it. To ship a change, bring `dev` into `prod` (section 7), then run `update.sh`. `TALENTSCOUT_BRANCH=<branch>` before either script deploys another branch, for example to try `dev` on a test server.

**Contents**

1. [How it fits together](#1-how-it-fits-together)
2. [Before you start](#2-before-you-start)
3. [Install the app](#3-install-the-app)
4. [The database on the VPS](#4-the-database-on-the-vps)
5. [Configuration reference (.env)](#5-configuration-reference-env)
6. [Domain and Cloudflare Zero Trust (DevOps)](#6-domain-and-cloudflare-zero-trust-devops)
7. [Updating](#7-updating)
8. [Day-to-day operations](#8-day-to-day-operations)
9. [Troubleshooting](#9-troubleshooting)
10. [Security checklist](#10-security-checklist)

---

## 1. How it fits together

```
Recruiter's browser
      │  https://talentscout.<company-domain>
      ▼
Cloudflare Access ── asks the recruiter to sign in (company email)
      │
      ▼
cloudflared tunnel ── outbound connection from the VPS; no open web ports
      │
      ▼
nginx on 127.0.0.1:80
      ├── /         → frontend/dist      (the built React app, static files)
      └── /api/*    → gunicorn on 127.0.0.1:5000  (the Flask API)
                          │
                          ├── PostgreSQL on 127.0.0.1:5432   (database: talentscout)
                          └── Apify, Gemini, RapidAPI over HTTPS
```

- **One server.** The app, the web server and the database all run on the VPS. PostgreSQL accepts connections from the server itself only.
- **No public web ports.** nginx listens on `127.0.0.1` only, and the firewall allows only SSH. The Cloudflare tunnel connects outward, so Cloudflare Access is the only way in. The app has no login of its own, so **this gate is essential**.
- **One worker process.** Gunicorn runs a single worker with 8 threads. The search queue's background thread and the live run progress both live inside that one process. Don't raise `--workers`.
- **Where things live on the server:**

| Path | What it is |
| --- | --- |
| `/opt/talentscout/app` | The cloned repository (owner: `talentscout`) |
| `/opt/talentscout/app/.env` | Settings and secrets (mode 600) |
| `/opt/talentscout/app/frontend/dist` | Built frontend served by nginx |
| `/opt/talentscout/app/output` | Search bookmarks and daily usage counters (no personal data) |
| `/opt/talentscout/venv` | Python virtual environment |
| `/opt/talentscout/.ssh` | The read-only GitHub deploy key |
| `/etc/systemd/system/talentscout.service` | The API service (from `deploy/talentscout.service`) |
| `/etc/nginx/sites-available/talentscout` | The web server site (from `deploy/nginx-talentscout.conf`) |
| `/var/lib/postgresql/` | PostgreSQL data files |
| `/var/backups/talentscout` | Nightly database backups (root only) |

**Files in this folder:**

| File | Purpose |
| --- | --- |
| `install.sh` | **The one command:** app user, deploy key, clone, then `setup.sh`, API keys and Cloudflare tunnel |
| `setup.sh` | Server setup from a clone: packages, Node 22, database, `.env`, build, services, firewall |
| `update.sh` | Pull the latest `prod`, rebuild, restart |
| `common.sh` | Shared settings and steps for the scripts |
| `talentscout.service` | systemd unit that runs gunicorn |
| `nginx-talentscout.conf` | nginx site: built frontend plus `/api` proxy |
| `backup.sh`, `talentscout-backup.cron` | Nightly `pg_dump`, kept 14 days |

## 2. Before you start

**Server**
- Ubuntu 24.04 LTS (22.04 also works), with at least 2 GB RAM, 1 vCPU and 20 GB disk. On a 1 GB server, `setup.sh` adds a 2 GB swap file so the frontend build doesn't run out of memory.
- SSH access as a user that can run `sudo`.
- Outbound internet access, for apt, npm, pip, GitHub and the APIs.

**Accounts and keys** (the installer asks for them; you type them on the server yourself)

| Key | Where to get it | Needed |
| --- | --- | --- |
| `GEMINI_API_KEY` | Google AI Studio → API keys | Yes: scores candidates |
| `APIFY_API_TOKEN` | Apify Console → Settings → API & Integrations | Yes: finds and fetches profiles |
| `RAPIDAPI_KEY` | RapidAPI → LinkedIn Master API subscription | Optional: backup source |

**People**
- **You** run the commands in section 3.
- **DevOps** sets up the domain and Cloudflare Zero Trust (section 6). Nobody should get the link before Cloudflare Access is in place.

## 3. Install the app

One script, `deploy/install.sh`, takes a fresh VPS all the way to a running app. It stops only for what only you can do:
- adding the deploy key on GitHub;
- typing the API keys;
- pasting the Cloudflare tunnel token from DevOps (optional; you can skip it and run the script again later).

### 3.1 Put the installer on the VPS

The repository is private, so the server can't download the script by itself yet. Copy it from your laptop, from the project folder (PowerShell):

```powershell
scp deploy\install.sh <your-user>@<vps-address>:~/
```

Or, on the VPS, run `nano ~/install.sh`, paste the file's contents, save with **Ctrl+O**, **Enter**, then exit with **Ctrl+X**.

### 3.2 Run it

```bash
sudo bash ~/install.sh
```

It takes 5–15 minutes and prints a `==>` line for each stage:

| Stage | What happens |
| --- | --- |
| Tools | Installs `git`, `curl` and `python3`, needed to fetch the code |
| App user and deploy key | Creates the system user `talentscout` (no password, no login) and an SSH key for it |
| Connecting to GitHub | Trusts GitHub's host keys, read from `api.github.com`. If GitHub doesn't accept the key yet, **it prints the key and waits**. Add it at the repository's **Settings → Deploy keys → Add deploy key** with **Allow write access** off, then press Enter |
| Cloning | Clones the repository to `/opt/talentscout/app`, then continues with the repository's own copy of the installer |
| Swap | Adds a 2 GB swap file, only if the server has under 1.5 GB RAM |
| System packages | `python3-venv`, `postgresql`, `nginx`, `ufw`, `openssl` |
| Node.js 22 | From NodeSource's apt repository (the frontend needs Node 20 or newer; Ubuntu ships 18) |
| PostgreSQL database | Creates the `talentscout` role with a random password and the `talentscout` database. See [section 4](#4-the-database-on-the-vps) |
| Writing .env | Copies `.env.example` to `.env` (mode 600) and fills in `DATABASE_URL` and `INTERNAL_API_TOKEN`. Values are never printed |
| Python packages | Creates `/opt/talentscout/venv` and installs `requirements.txt` (including gunicorn) |
| Frontend build | `npm ci` and `npm run build`, which produces `frontend/dist` |
| Service and web server | Installs the systemd unit, nginx site and backup cron, checks nginx with `nginx -t`, then starts PostgreSQL, the app and nginx |
| Firewall | Allows the port(s) SSH really uses and turns on `ufw`. Nothing else is reachable from outside |
| Health check | Waits for the app to answer on `http://127.0.0.1/api/scraper/status` |
| API keys | **Asks** for the Gemini key, the Apify token and (optional) the RapidAPI key. Typing is hidden, and each key is written only to `.env`. Then it restarts the app |
| Cloudflare tunnel | **Asks** for the tunnel token from DevOps (Enter skips). With a token, it installs `cloudflared` from Cloudflare's apt repository and starts it as a service |
| Status | Shows whether `postgresql`, `talentscout`, `nginx` and `cloudflared` are active, and how many roles are in the Role Master |

**Running it again is safe and useful.** Finished steps are skipped, and the code is updated. The script only asks for keys that are still empty and only connects the tunnel if it isn't running yet. Run it again, for example, once DevOps sends the tunnel token.

If the VPS provider already runs its own firewall, or SSH is reached some unusual way, skip the firewall step:

```bash
sudo SKIP_FIREWALL=1 bash ~/install.sh
```

To change a key later, edit `/opt/talentscout/app/.env` (`sudo nano …`), then run `sudo systemctl restart talentscout`.

### 3.3 Check the installation

Run each check and compare it with the expected result:

```bash
systemctl status talentscout --no-pager
```
Expected: `active (running)`.

```bash
curl -s http://127.0.0.1/api/roles | head -c 300; echo
```
Expected: JSON that starts with `{"active_count":114,...`, the Role Master seeded on first start.

```bash
sudo nginx -t
```
Expected: `syntax is ok` and `test is successful`.

```bash
sudo ufw status
```
Expected: `Status: active`, with only your SSH port allowed.

```bash
sudo ss -tlnp | grep -E ':(80|5000|5432)\b'
```
Expected: every line shows `127.0.0.1` (or `[::1]` for 5432), never `0.0.0.0`.

```bash
cd /opt/talentscout/app && sudo -u talentscout /opt/talentscout/venv/bin/python -m unittest discover -s backend/tests
```
Expected: `OK`. The tests use an in-memory SQLite database and call no paid API.

Then hand section 6 to DevOps, unless the tunnel is already connected.

### 3.4 Step by step instead

These are the same steps the installer runs, for when you'd rather do them by hand. Run everything on the VPS.

#### Step 1: Update the server

```bash
sudo apt update && sudo apt -y upgrade
sudo reboot        # only if the upgrade asks for it
```

#### Step 2: Create the app user and a deploy key

The app runs as its own system user, `talentscout`, which has no password and cannot log in. The repository is private, so that user gets an SSH key that GitHub accepts as a read-only **deploy key**.

```bash
sudo adduser --system --group --home /opt/talentscout talentscout
sudo -u talentscout mkdir -m 700 -p /opt/talentscout/.ssh
sudo -u talentscout ssh-keygen -t ed25519 -N "" -C "talentscout-vps" -f /opt/talentscout/.ssh/id_ed25519
sudo cat /opt/talentscout/.ssh/id_ed25519.pub
```

Copy the line that starts with `ssh-ed25519`, then on GitHub:
1. Open the repository, then **Settings → Deploy keys → Add deploy key**.
2. Title: `TalentScout VPS`. Paste the key.
3. Leave **Allow write access** off, then click **Add key**.

#### Step 3: Clone the repository

```bash
sudo -u talentscout git clone --branch prod git@github.com:manveethshetty/linkedin-scraper.git /opt/talentscout/app
```

The first time, SSH shows GitHub's key fingerprint and asks `Are you sure you want to continue connecting?`. Type `yes` only if the fingerprint matches one on [GitHub's SSH key fingerprints](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/githubs-ssh-key-fingerprints) page.

#### Step 4: Run the server setup

```bash
cd /opt/talentscout/app
sudo bash deploy/setup.sh
```

It takes 3–10 minutes and prints a `==>` line for each stage:

| Stage | What happens |
| --- | --- |
| Swap | Adds a 2 GB swap file, only if the server has under 1.5 GB RAM |
| System packages | `python3-venv`, `postgresql`, `nginx`, `ufw`, `git`, `curl`, `openssl` |
| Node.js 22 | From NodeSource's apt repository (the frontend needs Node 20 or newer; Ubuntu ships 18) |
| PostgreSQL database | Creates the `talentscout` role with a random password and the `talentscout` database. See [section 4](#4-the-database-on-the-vps) |
| Writing .env | Copies `.env.example` to `.env` (mode 600) and fills in `DATABASE_URL` and `INTERNAL_API_TOKEN`. Values are never printed |
| Python packages | Creates `/opt/talentscout/venv` and installs `requirements.txt` (including gunicorn) |
| Frontend build | `npm ci` and `npm run build`, which produces `frontend/dist` |
| Service and web server | Installs the systemd unit, nginx site and backup cron, checks nginx with `nginx -t`, then starts everything |
| Firewall | Allows the port(s) SSH really uses and turns on `ufw`. Nothing else is reachable from outside |
| Health check | Waits for `http://127.0.0.1/api/scraper/status` to answer |

The script is safe to run again. It keeps an existing `.env`, database and swap file.

If the VPS provider already runs its own firewall, or SSH is reached some unusual way, skip the firewall step:

```bash
sudo SKIP_FIREWALL=1 bash deploy/setup.sh
```

#### Step 5: Add the API keys

```bash
sudo nano /opt/talentscout/app/.env
```

1. Fill in `GEMINI_API_KEY=`, `APIFY_API_TOKEN=` and, if you use the backup source, `RAPIDAPI_KEY=`. Paste each value directly after the `=`, with no quotes or spaces.
2. Save with **Ctrl+O**, **Enter**, then exit with **Ctrl+X**.
3. Restart the app so it reads the file:

```bash
sudo systemctl restart talentscout
```

Every other setting has a working default. See [section 5](#5-configuration-reference-env).

## 4. The database on the VPS

TalentScout stores everything in one PostgreSQL database on the VPS:
- candidates, Gemini scores and screenings;
- searches and their runs;
- tags, rejections and the blocklist;
- the Role Master.

`setup.sh` creates it for you. This section explains what it does, how to do the same by hand, and how to look after the database.

### 4.1 What setup.sh does

1. Installs PostgreSQL from Ubuntu (version 16 on 24.04, 14 on 22.04) and starts it. Ubuntu's default `listen_addresses = 'localhost'` means it only accepts connections from the server itself.
2. Creates a login role `talentscout` with a random 48-character password.
3. Creates the database `talentscout`, owned by that role.
4. Writes the connection string into `.env`:
   ```
   DATABASE_URL=postgresql+psycopg://talentscout:<password>@127.0.0.1:5432/talentscout
   ```
5. On first start, the app's `create_app()` creates every table at the latest schema (`db.create_all()`). It then fills the Role Master from `backend/app/data/role_catalog.json`.

A new database needs **none** of the files in `backend/migrations/`. Those are only for upgrading a database that already exists (see 4.6).

### 4.2 Setting up the database by hand

Use this if you want to see each step, or if you skipped `setup.sh`.

**1. Install and start PostgreSQL**

```bash
sudo apt install -y postgresql
sudo systemctl enable --now postgresql
sudo -u postgres psql -c "SELECT version();"
```

**2. Choose a password.** This prints a random one; copy it somewhere safe for the next two commands:

```bash
openssl rand -hex 24
```

**3. Create the role and the database.** Replace `PASTE_PASSWORD_HERE`:

```bash
sudo -u postgres psql
```
```sql
CREATE ROLE talentscout WITH LOGIN PASSWORD 'PASTE_PASSWORD_HERE';
CREATE DATABASE talentscout OWNER talentscout;
\q
```

**4. Test the login** (it asks for the password):

```bash
psql "postgresql://talentscout@127.0.0.1:5432/talentscout" -c "SELECT current_user, current_database();"
```

**5. Put the connection string in `.env`.** If `.env` doesn't exist yet, create it from the example first:

```bash
sudo -u talentscout cp /opt/talentscout/app/.env.example /opt/talentscout/app/.env
sudo chmod 600 /opt/talentscout/app/.env
sudo nano /opt/talentscout/app/.env
```

Set this line, using the same password:

```
DATABASE_URL=postgresql+psycopg://talentscout:PASTE_PASSWORD_HERE@127.0.0.1:5432/talentscout
```

The `+psycopg` part is required: it tells SQLAlchemy to use the psycopg 3 driver. Hex passwords need no escaping. If you choose a password with `@ : / ? #` in it, those characters must be percent-encoded.

**6. Start the app and confirm the tables were created**

```bash
sudo systemctl restart talentscout
sudo -u postgres psql talentscout -c "\dt"
sudo -u postgres psql talentscout -c "SELECT count(*) FROM roles;"
```

Expected: nine tables (`candidates`, `role_scores`, `role_screenings`, `searches`, `search_runs`, `roles`, `tags`, `candidate_tags`, `blocked_profiles`) and 114 roles.

### 4.3 Looking inside the database

```bash
sudo -u postgres psql talentscout
```

Useful queries:

```sql
\dt                                                         -- list tables
SELECT count(*) FROM candidates;                            -- people stored
SELECT count(*) FROM candidates WHERE rejected_at IS NOT NULL;
SELECT technical_role, work_location, created_at FROM searches ORDER BY created_at DESC LIMIT 10;
SELECT status, profiles_to_fetch, created_at FROM search_runs ORDER BY created_at DESC LIMIT 10;
SELECT name, department FROM roles WHERE archived_at IS NULL ORDER BY department, name;
\q
```

Read freely, but make changes through the app. It keeps scores, screenings and the blocklist consistent.

### 4.4 Changing the database password

```bash
NEW=$(openssl rand -hex 24)
sudo -u postgres psql -q <<< "ALTER ROLE talentscout WITH PASSWORD '$NEW';"
sudo sed -i "s|^DATABASE_URL=.*|DATABASE_URL=postgresql+psycopg://talentscout:$NEW@127.0.0.1:5432/talentscout|" /opt/talentscout/app/.env
unset NEW
sudo systemctl restart talentscout
```

### 4.5 Backups and restore

**Schedule.** A backup runs every night at 02:30 (`/etc/cron.d/talentscout-backup`). It writes `/var/backups/talentscout/talentscout-YYYYMMDD-HHMM.dump` and deletes files older than 14 days.

**Taking and listing backups:**

```bash
sudo /usr/local/sbin/talentscout-backup          # back up now
sudo ls -lh /var/backups/talentscout             # list backups
```

**Restoring** (this replaces the current data with the backup's):

```bash
sudo systemctl stop talentscout
sudo -u postgres pg_restore --clean --if-exists -d talentscout /var/backups/talentscout/talentscout-YYYYMMDD-HHMM.dump
sudo systemctl start talentscout
```

**Keep backups private.** They hold candidates' personal data. Keep them on the server, or copy them only to storage with the same access rules.

**Backups don't survive the server.** They sit on the same disk as the database. For protection against losing the VPS itself, also turn on the provider's snapshot or backup feature.

### 4.6 Applying a schema migration later

When a new file appears in `backend/migrations/` (for example `009_something.sql`), apply it **before** restarting the new code:

```bash
cd /opt/talentscout/app && sudo -u talentscout git pull --ff-only origin prod
sudo -u postgres psql talentscout -v ON_ERROR_STOP=1 -f backend/migrations/009_something.sql
sudo bash deploy/update.sh
```

Take a backup first (`sudo /usr/local/sbin/talentscout-backup`).

### 4.7 Optional: copying data from a laptop

The server started with an empty database. If you ever want to move a laptop's data across:

1. **On Windows** (PowerShell), dump to plain SQL. Plain SQL loads into any PostgreSQL version, while custom-format dumps don't load into older ones:
   ```powershell
   & "C:\Program Files\PostgreSQL\17\bin\pg_dump.exe" --no-owner --no-privileges -h localhost -U <local_user> -d <local_db> -f talentscout.sql
   scp talentscout.sql <you>@<vps>:/tmp/
   ```
2. **On the VPS**, stop the app and load the file into an empty database. `SET ROLE` makes the `talentscout` user own the loaded tables. The `sed` line removes a setting that PostgreSQL 17's `pg_dump` writes and older servers reject.
   ```bash
   sudo systemctl stop talentscout
   sed -i '/^SET transaction_timeout/d' /tmp/talentscout.sql
   sudo -u postgres dropdb talentscout
   sudo -u postgres createdb -O talentscout talentscout
   sudo -u postgres psql talentscout -v ON_ERROR_STOP=1 -c "SET ROLE talentscout" -f /tmp/talentscout.sql
   shred -u /tmp/talentscout.sql
   sudo systemctl start talentscout
   ```
3. Copy the laptop's `output/api-search-progress.json` to the VPS (`scp` it to `/tmp/` as above), then install it for the app. Searches then continue from the same result pages instead of paying for them again:
   ```bash
   sudo install -o talentscout -g talentscout -m 600 /tmp/api-search-progress.json /opt/talentscout/app/output/
   rm /tmp/api-search-progress.json
   ```

The file contains personal data: delete it from both machines once it's loaded.

### 4.8 Starting over with an empty database

This **permanently deletes** every candidate, score and search. Take a backup first.

```bash
sudo systemctl stop talentscout
sudo -u postgres dropdb talentscout
sudo -u postgres createdb -O talentscout talentscout
sudo -u talentscout rm -f /opt/talentscout/app/output/*.json
sudo systemctl start talentscout
```

## 5. Configuration reference (.env)

The app reads `/opt/talentscout/app/.env` when it starts. After any change, run `sudo systemctl restart talentscout`. Empty values use the default.

| Setting | Default | What it does |
| --- | --- | --- |
| `DATABASE_URL` | none (required) | PostgreSQL connection string. Written by `setup.sh` |
| `GEMINI_API_KEY` | none (required) | Google Gemini key, used for scoring, title shortlists and title suggestions |
| `GEMINI_MODEL` | `gemini-3.5-flash` | Gemini model name |
| `GEMINI_CONCURRENCY` | `3` | Assessments run at the same time (1–8) |
| `CANDIDATE_SOURCE` | `apify` | Where people come from: `apify` or `linkedin_master` |
| `CANDIDATE_FALLBACK_SOURCE` | none | Tried when the main source fails or finds nobody. `linkedin_master` needs `RAPIDAPI_KEY` |
| `APIFY_API_TOKEN` | none (required for `apify`) | Apify API token |
| `APIFY_MAX_CHARGE_USD` | `1` | Most one Apify search run may charge. The profile-fetch cap rises with the number of profiles requested |
| `APIFY_PROFILE_SCRAPER_MODE` | Full | The profile scraper's mode text. Empty means full profiles (jobs and skills) |
| `SCRAPER_TIMEOUT_MINUTES` | `30` (example file: `180`) | Safety net: an Apify run still going after this long is aborted |
| `RAPIDAPI_KEY` | none | Key for the LinkedIn Master API backup |
| `MAX_STORED_ASSESSMENTS_PER_RUN` | `30` | Already-stored people scored per run for a role they were never scored for |
| `MAX_SCREENED_PER_RUN` | `300` | Already-stored people shortlisted by job title per run |
| `MIN_ROLE_FIT` | `50` | Results hide people below this role fit (they stay stored) |
| `INTERNAL_API_TOKEN` | none | Bearer token for the privacy deletion route `DELETE /api/internal/candidates/<id>`. Written by `setup.sh` |
| `FRONTEND_ORIGIN` | empty on the server | Only for a frontend on another origin (the Vite dev server locally). Leave empty: nginx serves the app and API together |
| `VITE_API_BASE_URL` | empty | Read when the frontend is **built**. Leave empty. It must never hold a secret, because it ends up in the browser |

**How many profiles a search fetches** isn't a setting. Recruiters enter it on the search form (1–500), and there is no daily cap.

**Apify free plan.** It allows at most 10 profiles per profile-fetch run. A larger search fails with Apify's message, and the result page is kept for next time. Use 10 or fewer until the account is upgraded.

## 6. Domain and Cloudflare Zero Trust (DevOps)

The app is ready on `http://127.0.0.1:80` of the VPS and isn't reachable from outside. To publish it:

1. **Tunnel.**
   - In the Cloudflare dashboard, go to **Zero Trust → Networks → Tunnels → Create a tunnel** and choose type *Cloudflared*.
   - Cloudflare then shows an install command ending in a long **token**. Either send that token to whoever runs `install.sh`, which asks for it and installs `cloudflared` as a service, or run Cloudflare's Debian/Ubuntu command on the VPS yourself. Either way, the service connects outward to Cloudflare.
2. **Public hostname.**
   - Add one to the tunnel, for example `talentscout.<company-domain>`.
   - Service: `HTTP`, URL `127.0.0.1:80`. Use `127.0.0.1` rather than `localhost`, because nginx doesn't listen on IPv6.
3. **Access application** (do this **before** sharing the link):
   - Go to **Zero Trust → Access → Applications → Add an application → Self-hosted**, with the same hostname.
   - Add a policy with action **Allow** and an **Include** rule: the talent acquisition team's emails, or an email-domain rule for the company domain.
   - Choose a session duration, for example 24 hours.
4. **Firewalls.** Don't open ports 80 or 443 on the VPS or in the provider's firewall. A tunnel needs only outbound traffic.
5. **Check.**
   - Open the hostname in a private browser window: Cloudflare's sign-in page must appear first.
   - Sign in. TalentScout should open, and the sidebar should show Role Master 114.

**Using a proxied DNS record instead of a tunnel.** In that case nginx must listen on a public address and accept only [Cloudflare's IP ranges](https://www.cloudflare.com/ips/), and the firewall must allow 80/443 from those ranges only. Change `listen` in `nginx-talentscout.conf` and the firewall together. Without the IP restriction, anyone could bypass Access by going to the server's IP.

The app itself needs no domain setting. The frontend and API share one origin.

## 7. Updating

First bring the tested work from `dev` into `prod`, on your laptop:

```powershell
git switch prod
git pull
git merge --ff-only dev
git push
git switch dev
```

Then on the VPS:

```bash
sudo bash /opt/talentscout/app/deploy/update.sh
```

It does the following:
1. **Checks for running searches.** It refuses while a search is queued or running, because a restart would fail it. Wait for it to finish, or run `sudo FORCE=1 bash …/update.sh`.
2. **Pulls** `prod`, fast-forward only. A clone that was on another branch, such as `main`, is moved to `prod`.
3. **Reinstalls and rebuilds**: Python packages, then the frontend.
4. **Reinstalls** the service, nginx and backup files, so changes to them take effect.
5. **Restarts** the app and waits for the health check.

If the update includes a new migration file, follow 4.6 instead.

## 8. Day-to-day operations

| Task | Command |
| --- | --- |
| Is it running? | `systemctl status talentscout --no-pager` |
| Follow app logs | `sudo journalctl -u talentscout -f` |
| Logs from the last hour | `sudo journalctl -u talentscout --since "1 hour ago" --no-pager` |
| Restart the app | `sudo systemctl restart talentscout` |
| nginx logs | `sudo tail -f /var/log/nginx/access.log /var/log/nginx/error.log` |
| Back up now | `sudo /usr/local/sbin/talentscout-backup` |
| Disk space | `df -h /` and `sudo du -sh /var/lib/postgresql /var/backups/talentscout` |
| Today's profile count | `sudo cat /opt/talentscout/app/output/api-daily-usage.json` |
| OS security updates | `sudo apt update && sudo apt -y upgrade` (then `sudo systemctl restart talentscout`) |

**Restarts and searches.** A search that is running during a restart or reboot is marked failed when the app comes back. Its result page is kept, so running it again costs nothing extra for pages already read.

## 9. Troubleshooting

| Symptom | Likely cause | Fix |
| --- | --- | --- |
| `git clone` says `Permission denied (publickey)` | Deploy key not added, or added to the wrong repository | Run `install.sh` again: it prints the key to add. Test with `sudo -u talentscout ssh -T git@github.com` |
| `setup.sh` stops at the frontend build with `Killed` | Out of memory | Add swap (`sudo fallocate -l 2G /swapfile && sudo chmod 600 /swapfile && sudo mkswap /swapfile && sudo swapon /swapfile`) and run it again |
| Health check fails, logs say `Set DATABASE_URL` | `.env` is missing the line | Check `.env` (section 4.2, step 5) |
| Logs say `password authentication failed` | Password in `.env` differs from the database's | Reset it with section 4.4 |
| Browser shows `502 Bad Gateway` | The API isn't running | `systemctl status talentscout`, then `journalctl -u talentscout -n 50` |
| The page loads but lists are empty or show errors | An API key is missing or wrong | Check `.env`, restart, and look for the provider's message in the logs or on the failed run |
| A search fails with "Gemini … 404" | Retired model name | Set `GEMINI_MODEL=gemini-3.5-flash` and restart |
| A search fails with "Free users are limited to 10 items per run" | Apify free plan | Use 10 profiles or fewer, or upgrade the Apify plan |
| Reloading a page such as `/roles` gives 404 | nginx site not active | `ls /etc/nginx/sites-enabled/`, then `sudo nginx -t && sudo systemctl reload nginx` |
| Locked out of SSH after the firewall step | SSH uses a port `sshd -T` didn't report | Use the provider's web console, then `sudo ufw allow <port>/tcp` |
| The domain shows the app **without** a Cloudflare sign-in | No Access application on that hostname | Section 6, step 3, at once |

## 10. Security checklist

- [ ] The repository deploy key is **read-only**.
- [ ] `.env` is mode 600 and owned by `talentscout` (`ls -l /opt/talentscout/app/.env`).
- [ ] `ss -tlnp` shows 80, 5000 and 5432 on loopback only, and `ufw status` allows SSH only.
- [ ] A private browser window gets the Cloudflare Access sign-in before the app.
- [ ] The Access policy lists only the people who should see candidates.
- [ ] Backups stay in `/var/backups/talentscout` (root only), and provider snapshots are turned on.
- [ ] Only people who manage the server get SSH access. Consider key-only SSH (`PasswordAuthentication no`).
- [ ] API keys are typed on the server only, and never committed or pasted in chat.

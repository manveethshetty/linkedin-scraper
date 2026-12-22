# Deploying TalentScout on a VPS

Runs on one Ubuntu 22.04 or 24.04 server: 2 GB RAM and 1 vCPU are enough. On a 1 GB server, `setup.sh` adds swap automatically.

```
Cloudflare Access (login) ─► cloudflared tunnel ─► nginx 127.0.0.1:80
                                                     ├─ /        frontend/dist (built React app)
                                                     └─ /api/*   gunicorn 127.0.0.1:5000 (Flask)
                                                                   └─ PostgreSQL (local)
```

The app has no login of its own, so **Cloudflare Access is its only gate**.
- nginx listens on 127.0.0.1 only, and the firewall allows only SSH.
- The tunnel connects outward, so nobody can reach the app without passing Cloudflare Access.
- Gunicorn runs a single worker process on purpose: the search queue's background thread and the run progress live inside it. Don't raise `--workers`.

| File | Purpose |
| --- | --- |
| `setup.sh` | One-time install: packages, Node 22, database, `.env`, build, services, firewall |
| `update.sh` | Pull the latest `main`, rebuild, restart |
| `common.sh` | Shared settings and steps for the two scripts |
| `talentscout.service` | systemd unit (gunicorn) |
| `nginx-talentscout.conf` | nginx site: the built frontend plus `/api` proxy |
| `backup.sh`, `talentscout-backup.cron` | Nightly `pg_dump`, kept 14 days in `/var/backups/talentscout` (root only) |

## First install

Run these on the VPS as a user with `sudo`.

**1. Update the server**

```bash
sudo apt update && sudo apt -y upgrade
```

**2. Create the app user and a read-only deploy key for the private repository**

```bash
sudo adduser --system --group --home /opt/talentscout talentscout
sudo -u talentscout mkdir -m 700 -p /opt/talentscout/.ssh
sudo -u talentscout ssh-keygen -t ed25519 -N "" -C "talentscout-vps" -f /opt/talentscout/.ssh/id_ed25519
sudo cat /opt/talentscout/.ssh/id_ed25519.pub
```

Add the printed public key on GitHub:
- Open the repository's **Settings → Deploy keys → Add deploy key**.
- Give it a title such as "TalentScout VPS" and paste the key.
- Leave **Allow write access** off.

**3. Clone**

```bash
sudo -u talentscout git clone git@github.com:manveethshetty/linkedin-scraper.git /opt/talentscout/app
```

The first time, SSH asks whether to trust `github.com`. Type `yes` only if the fingerprint shown matches one listed on [GitHub's SSH key fingerprints](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/githubs-ssh-key-fingerprints) page.

**4. Install**

```bash
cd /opt/talentscout/app && sudo bash deploy/setup.sh
```

This takes a few minutes. It ends with a health check and the firewall status, which should allow only SSH. The script:
- creates the PostgreSQL database with a random password;
- writes `/opt/talentscout/app/.env` (mode 600, never printed);
- builds the app and starts it.

The empty database is created on first start, and the Role Master fills itself from the catalog. Migrations are only for databases that already exist.

If SSH listens on a port that `sshd -T` doesn't report, or the provider already runs its own firewall, run it as `sudo SKIP_FIREWALL=1 bash deploy/setup.sh`.

**5. Add the API keys**

```bash
sudo nano /opt/talentscout/app/.env
```

Fill in `GEMINI_API_KEY`, `APIFY_API_TOKEN` and, for the backup source, `RAPIDAPI_KEY`. Save, then restart the app:

```bash
sudo systemctl restart talentscout
```

**6. Check**

```bash
systemctl status talentscout --no-pager
curl -s http://127.0.0.1/api/roles | head -c 300; echo
sudo nginx -t
sudo ufw status
sudo ss -tlnp | grep -E ':(80|5000)\b'
cd /opt/talentscout/app && sudo -u talentscout /opt/talentscout/venv/bin/python -m unittest discover -s backend/tests
```

What to expect:
- `/api/roles` returns the seeded roles.
- `ss` shows ports 80 and 5000 on `127.0.0.1` only.
- The tests pass. They use SQLite in memory and call no paid API.

## For DevOps: domain and Cloudflare Zero Trust

1. **Tunnel.** In Cloudflare Zero Trust, go to **Networks → Tunnels** and create a tunnel. Install `cloudflared` on this VPS with the command Cloudflare shows.
2. **Public hostname.** Add one, for example `talentscout.<company-domain>`, with service `http://127.0.0.1:80`. Use `127.0.0.1` rather than `localhost`: nginx doesn't listen on IPv6.
3. **Access application.** In **Access → Applications**, add a *self-hosted* application for that hostname. Its policy should allow only the talent acquisition team, by email or an email-domain group. Do this **before** sharing the link: without it the hostname is open to anyone.
4. **No public ports.** Don't open ports 80 or 443 on the VPS or the provider's firewall. With a tunnel, none are needed.

**If you'd rather use a proxied DNS record than a tunnel:** nginx must then listen publicly and accept only [Cloudflare's IP ranges](https://www.cloudflare.com/ips/). Change `listen` in `nginx-talentscout.conf` and the firewall together.

Nothing in the app needs the domain name. The frontend and API share one origin, so `FRONTEND_ORIGIN` and `VITE_API_BASE_URL` stay empty.

## Updating

After new commits reach `main` on GitHub:

```bash
sudo bash /opt/talentscout/app/deploy/update.sh
```

It refuses while a search is queued or running, because a restart would fail it. Wait, or run with `FORCE=1`.

If a commit adds a file to `backend/migrations/`, apply it before updating:

```bash
cd /opt/talentscout/app && sudo -u talentscout git pull --ff-only
sudo -u postgres psql talentscout -f /opt/talentscout/app/backend/migrations/NNN_name.sql
sudo bash deploy/update.sh
```

## Day to day

| Task | Command |
| --- | --- |
| App logs | `sudo journalctl -u talentscout -f` |
| Restart | `sudo systemctl restart talentscout` |
| nginx logs | `sudo tail -f /var/log/nginx/access.log /var/log/nginx/error.log` |
| Backup now | `sudo /usr/local/sbin/talentscout-backup` |
| Restore a backup | `sudo systemctl stop talentscout && sudo -u postgres pg_restore --clean --if-exists -d talentscout /var/backups/talentscout/<file>.dump && sudo systemctl start talentscout` |

The backups hold candidates' personal data. Keep them on this server, or copy them only to storage with the same access rules.

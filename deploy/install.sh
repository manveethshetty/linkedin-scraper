#!/usr/bin/env bash
# TalentScout: the whole install on a fresh Ubuntu VPS, in one command.
#
#   sudo bash install.sh
#
# It creates the app user and a read-only GitHub deploy key (and waits while
# you add the key on GitHub), clones the repository, runs deploy/setup.sh
# (packages, PostgreSQL, .env, build, services, firewall), asks for the API
# keys, and can connect the Cloudflare tunnel. Running it again is safe:
# finished steps are skipped and the code is updated.
set -euo pipefail

REPO=git@github.com:manveethshetty/linkedin-scraper.git
BRANCH=${TALENTSCOUT_BRANCH:-prod}   # the server runs prod; work happens on dev
APP_USER=talentscout
APP_HOME=/opt/talentscout
APP_DIR=$APP_HOME/app
KEY=$APP_HOME/.ssh/id_ed25519

step() { printf '\n==> %s\n' "$*"; }
fail() { printf 'Error: %s\n' "$*" >&2; exit 1; }
as_app() { sudo -u "$APP_USER" -H "$@"; }

# Everything runs inside main(), which bash reads in full before starting.
main() {
    [[ $EUID -eq 0 ]] || fail "run it with sudo: sudo bash install.sh"
    grep -qi '^ID=ubuntu' /etc/os-release || fail "this installer is for Ubuntu 22.04 or 24.04."
    cd /

    step "Tools needed to fetch the code"
    export DEBIAN_FRONTEND=noninteractive
    apt-get update -q
    apt-get install -y -q git openssh-client curl python3 ca-certificates sudo

    create_app_user
    trust_github
    get_code

    # Continue with the repository's own copy of this script, so a copy
    # brought over earlier still runs the latest steps.
    if [[ ${TALENTSCOUT_FROM_REPO:-0} != 1 ]]; then
        TALENTSCOUT_FROM_REPO=1 exec bash "$APP_DIR/deploy/install.sh"
    fi

    TALENTSCOUT_INSTALLER=1 bash "$APP_DIR/deploy/setup.sh"
    source "$APP_DIR/deploy/common.sh"
    ask_for_api_keys
    connect_cloudflare
    summary
}

create_app_user() {
    step "App user '$APP_USER' and its deploy key"
    id "$APP_USER" >/dev/null 2>&1 || adduser --system --group --home "$APP_HOME" "$APP_USER"
    install -d -o "$APP_USER" -g "$APP_USER" -m 711 "$APP_HOME"
    install -d -o "$APP_USER" -g "$APP_USER" -m 700 "$APP_HOME/.ssh"
    [[ -f $KEY ]] || as_app ssh-keygen -q -t ed25519 -N "" -C "talentscout-vps" -f "$KEY"
}

trust_github() {
    # GitHub's SSH host keys, fetched over HTTPS from GitHub's own API, so the
    # first clone needs no "are you sure?" question.
    local known=$APP_HOME/.ssh/known_hosts
    grep -q '^github.com ' "$known" 2>/dev/null && return
    local keys
    keys=$(curl -fsSL https://api.github.com/meta | python3 -c '
import json, sys
for key in json.load(sys.stdin)["ssh_keys"]:
    print("github.com", key)
')
    [[ -n $keys ]] || fail "could not read GitHub's SSH keys from api.github.com."
    printf '%s\n' "$keys" >> "$known"
    chown "$APP_USER:$APP_USER" "$known"
    chmod 644 "$known"
}

get_code() {
    if [[ -d $APP_DIR/.git ]]; then
        step "Updating the code ($BRANCH)"
        as_app git -C "$APP_DIR" fetch -q origin "+refs/heads/$BRANCH:refs/remotes/origin/$BRANCH"
        if ! as_app git -C "$APP_DIR" show-ref --verify --quiet "refs/heads/$BRANCH"; then
            as_app git -C "$APP_DIR" branch -q --track "$BRANCH" "origin/$BRANCH"
        fi
        as_app git -C "$APP_DIR" checkout -q "$BRANCH"
        as_app git -C "$APP_DIR" merge -q --ff-only "origin/$BRANCH"
        return
    fi
    [[ ! -e $APP_DIR ]] || fail "$APP_DIR exists but is not a git clone. Move it away and run this again."

    step "Connecting to GitHub"
    until as_app git ls-remote "$REPO" HEAD >/dev/null 2>&1; do
        cat <<EOF

GitHub doesn't accept this server's key yet. Add it as a read-only deploy key:

  1. Open https://github.com/manveethshetty/linkedin-scraper/settings/keys
  2. Click "Add deploy key". Title: TalentScout VPS
  3. Paste this whole line as the key:

$(cat "$KEY.pub")

  4. Leave "Allow write access" OFF and click "Add key".

EOF
        [[ -t 0 ]] || fail "add the key on GitHub, then run this again."
        read -rp "Press Enter once the key is added (Ctrl+C to stop)... " _
    done
    step "Cloning the repository ($BRANCH)"
    as_app git clone -q --branch "$BRANCH" "$REPO" "$APP_DIR"
}

ask_for_api_keys() {
    local env_file=$APP_DIR/.env changed=0 name current value
    local -A labels=(
        [GEMINI_API_KEY]="Gemini API key (Google AI Studio)"
        [APIFY_API_TOKEN]="Apify API token (Apify Console > Settings > API & Integrations)"
        [RAPIDAPI_KEY]="RapidAPI key for the LinkedIn Master backup (optional, Enter to skip)"
    )
    for name in GEMINI_API_KEY APIFY_API_TOKEN RAPIDAPI_KEY; do
        current=$(grep -E "^$name=" "$env_file" | cut -d= -f2- | tr -d '\r[:space:]' || true)
        [[ -z $current ]] || continue
        if [[ $changed == 0 ]]; then
            step "API keys (typing is hidden; they are saved only in $env_file)"
            changed=-1
        fi
        if [[ ! -t 0 ]]; then
            echo "No terminal: add $name later with 'sudo nano $env_file'."
            continue
        fi
        read -rsp "${labels[$name]}: " value
        echo
        value=$(printf '%s' "$value" | tr -d '[:space:]')
        [[ -n $value ]] || continue
        ENV_NAME=$name ENV_VALUE=$value python3 - "$env_file" <<'PY'
import os, sys
path, name, value = sys.argv[1], os.environ["ENV_NAME"], os.environ["ENV_VALUE"]
lines = open(path, encoding="utf-8").read().splitlines()
for index, line in enumerate(lines):
    if line.startswith(name + "="):
        lines[index] = f"{name}={value}"
        break
else:
    lines.append(f"{name}={value}")
# Writing in place keeps the file's owner and its 600 mode.
with open(path, "w", encoding="utf-8") as handle:
    handle.write("\n".join(lines) + "\n")
PY
        changed=1
    done
    if [[ $changed == 1 ]]; then
        systemctl restart talentscout
        wait_until_healthy
    fi
}

connect_cloudflare() {
    step "Cloudflare tunnel"
    if systemctl is-active --quiet cloudflared 2>/dev/null; then
        echo "cloudflared is already running."
        return
    fi
    if [[ ! -t 0 ]]; then
        echo "Skipped (no terminal). DevOps can connect it later; see deploy/README.md, section 6."
        return
    fi
    cat <<'EOF'
DevOps creates the tunnel in Cloudflare Zero Trust (Networks > Tunnels) and
gives you its token, the long text after "cloudflared service install".
Its public hostname must point to http://127.0.0.1:80, and a Cloudflare Access
application must protect that hostname before anyone gets the link.
EOF
    local token
    read -rsp "Tunnel token (Enter to skip for now): " token
    echo
    token=${token##* }   # accept the whole "cloudflared service install <token>" line too
    if [[ -z $token ]]; then
        echo "Skipped. Run this installer again once DevOps sends the token."
        return
    fi
    if ! command -v cloudflared >/dev/null; then
        install -d -m 755 /usr/share/keyrings
        curl -fsSL https://pkg.cloudflare.com/cloudflare-main.gpg -o /usr/share/keyrings/cloudflare-main.gpg
        echo "deb [signed-by=/usr/share/keyrings/cloudflare-main.gpg] https://pkg.cloudflare.com/cloudflared any main" \
            > /etc/apt/sources.list.d/cloudflared.list
        apt-get update -q
        apt-get install -y -q cloudflared
    fi
    cloudflared service install "$token" >/dev/null
    systemctl enable --quiet --now cloudflared
    echo "cloudflared is connected."
}

summary() {
    step "Status"
    local service
    for service in postgresql talentscout nginx cloudflared; do
        printf '  %-12s %s\n' "$service" "$(systemctl is-active "$service" 2>/dev/null || true)"
    done
    local roles
    roles=$(curl -fsS http://127.0.0.1/api/roles 2>/dev/null \
        | python3 -c 'import json, sys; print(json.load(sys.stdin)["active_count"])' 2>/dev/null || echo "?")
    echo "  roles in the Role Master: $roles"
    grep -qE '^(GEMINI_API_KEY|APIFY_API_TOKEN)=$' "$APP_DIR/.env" \
        && echo "  Missing API keys: run this installer again, or edit $APP_DIR/.env."
    cat <<EOF

TalentScout is installed. The app answers on this server at http://127.0.0.1
and is reachable from outside only through the Cloudflare tunnel.
Checks and day-to-day commands: $APP_DIR/deploy/README.md
EOF
}

main "$@"

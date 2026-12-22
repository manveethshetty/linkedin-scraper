# Shared by setup.sh and update.sh. Not meant to be run on its own.

APP_USER=talentscout
APP_HOME=/opt/talentscout
APP_DIR=$APP_HOME/app
VENV=$APP_HOME/venv
DB_NAME=talentscout
DB_USER=talentscout
HEALTH_URL=http://127.0.0.1/api/scraper/status
# The branch the server runs. Work happens on dev; prod is what gets deployed.
DEPLOY_BRANCH=${TALENTSCOUT_BRANCH:-prod}

step() { printf '\n==> %s\n' "$*"; }
fail() { printf 'Error: %s\n' "$*" >&2; exit 1; }
as_app() { sudo -u "$APP_USER" -H "$@"; }

check_prerequisites() {
    [[ $EUID -eq 0 ]] || fail "run this with sudo."
    id "$APP_USER" >/dev/null 2>&1 || fail "the $APP_USER user does not exist yet (see deploy/README.md, step 2)."
    [[ -d $APP_DIR/.git ]] || fail "clone the repository to $APP_DIR first (see deploy/README.md, step 3)."
}

# Switch the clone to DEPLOY_BRANCH (a clone made from main moves over) and
# fast-forward it to GitHub's copy.
pull_deploy_branch() {
    local b=$DEPLOY_BRANCH
    as_app git -C "$APP_DIR" fetch -q origin "+refs/heads/$b:refs/remotes/origin/$b" \
        || fail "could not fetch branch '$b' from GitHub."
    if ! as_app git -C "$APP_DIR" show-ref --verify --quiet "refs/heads/$b"; then
        as_app git -C "$APP_DIR" branch -q --track "$b" "origin/$b"
    fi
    as_app git -C "$APP_DIR" checkout -q "$b"
    as_app git -C "$APP_DIR" merge -q --ff-only "origin/$b"
}

build_app() {
    step "Python packages"
    [[ -x $VENV/bin/python ]] || as_app python3 -m venv "$VENV"
    as_app "$VENV/bin/pip" install --quiet --upgrade pip
    as_app "$VENV/bin/pip" install --quiet -r "$APP_DIR/requirements.txt"

    step "Frontend build"
    as_app bash -c "cd '$APP_DIR/frontend' && npm ci --no-audit --no-fund --loglevel=error && npm run build"

    install -d -o "$APP_USER" -g "$APP_USER" -m 700 "$APP_DIR/output"
}

install_configs() {
    step "Service, web server and backup configuration"
    install -m 644 "$APP_DIR/deploy/talentscout.service" /etc/systemd/system/talentscout.service
    install -m 644 "$APP_DIR/deploy/nginx-talentscout.conf" /etc/nginx/sites-available/talentscout
    ln -sf /etc/nginx/sites-available/talentscout /etc/nginx/sites-enabled/talentscout
    # The stock site listens on every address; this server must not.
    rm -f /etc/nginx/sites-enabled/default
    # Root-owned copies, so the app user cannot change what cron runs as root.
    install -m 700 -o root -g root "$APP_DIR/deploy/backup.sh" /usr/local/sbin/talentscout-backup
    install -m 644 -o root -g root "$APP_DIR/deploy/talentscout-backup.cron" /etc/cron.d/talentscout-backup
    systemctl daemon-reload
    nginx -t
    systemctl enable --quiet nginx talentscout
    systemctl reload-or-restart nginx
}

wait_until_healthy() {
    step "Health check"
    for _ in $(seq 1 30); do
        if curl -fsS -o /dev/null "$HEALTH_URL"; then
            echo "The app answers on $HEALTH_URL."
            return 0
        fi
        sleep 1
    done
    echo "No answer after 30 seconds. Recent log lines:" >&2
    journalctl -u talentscout -n 30 --no-pager >&2
    return 1
}

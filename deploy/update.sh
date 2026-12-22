#!/usr/bin/env bash
# Pull the latest prod branch from GitHub, rebuild and restart.
#   sudo bash /opt/talentscout/app/deploy/update.sh
# TALENTSCOUT_BRANCH=<branch> deploys another branch instead of prod.
# Refuses while a search is queued or running (a restart would fail it);
# FORCE=1 restarts anyway.
set -euo pipefail

# Everything runs inside main(), which bash reads in full before starting,
# so the git pull below can safely change this file.
main() {
    source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
    cd /   # postgres and other users may not read the current folder
    check_prerequisites
    refuse_if_search_active

    step "Pulling the latest $DEPLOY_BRANCH"
    pull_deploy_branch

    build_app
    install_configs
    systemctl restart talentscout
    wait_until_healthy
    step "Updated to $(as_app git -C "$APP_DIR" log -1 --format='%h %s')"
}

refuse_if_search_active() {
    [[ ${FORCE:-0} == 1 ]] && return
    local active
    active=$(curl -fsS http://127.0.0.1/api/searches 2>/dev/null | python3 -c '
import json, sys
try:
    searches = json.load(sys.stdin).get("searches", [])
except ValueError:
    searches = []
print(sum(1 for s in searches if (s.get("run") or {}).get("status") in ("queued", "running")))
' || echo 0)
    if [[ $active != 0 ]]; then
        fail "$active search(es) still running. Wait for them to finish, or rerun with FORCE=1."
    fi
}

main "$@"

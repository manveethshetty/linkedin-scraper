#!/usr/bin/env bash
# Server install of TalentScout on Ubuntu 22.04 or 24.04, from a clone at
# /opt/talentscout/app. install.sh runs it for you; on its own:
#   cd /opt/talentscout/app && sudo bash deploy/setup.sh
# Safe to run again: it keeps an existing .env, database and swap file.
# Set SKIP_FIREWALL=1 to leave the firewall alone.
set -euo pipefail

main() {
    source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
    cd /   # postgres and other users may not read the current folder
    check_prerequisites
    chmod 711 "$APP_HOME"   # nginx may pass through to frontend/dist, not list it

    add_swap_if_small
    install_packages
    install_node
    create_database_and_env
    build_app
    install_configs
    systemctl restart talentscout
    configure_firewall
    wait_until_healthy

    step "Done"
    # install.sh asks for the keys itself right after this.
    if [[ ${TALENTSCOUT_INSTALLER:-0} != 1 ]] && grep -qE '^(GEMINI_API_KEY|APIFY_API_TOKEN)=$' "$APP_DIR/.env"; then
        echo "Next: add your API keys with 'sudo nano $APP_DIR/.env',"
        echo "then run 'sudo systemctl restart talentscout'."
    fi
}

add_swap_if_small() {
    local memory_kb
    memory_kb=$(awk '/^MemTotal/ {print $2}' /proc/meminfo)
    if (( memory_kb < 1500000 )) && [[ ! -f /swapfile ]]; then
        step "Adding a 2 GB swap file (under 1.5 GB of RAM)"
        fallocate -l 2G /swapfile
        chmod 600 /swapfile
        mkswap /swapfile >/dev/null
        swapon /swapfile
        grep -q '^/swapfile ' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
    fi
}

install_packages() {
    step "System packages"
    export DEBIAN_FRONTEND=noninteractive
    apt-get update -q
    apt-get install -y -q python3-venv python3-pip postgresql nginx ufw git curl \
        ca-certificates gnupg openssl
}

install_node() {
    # react-router needs Node 20 or newer; Ubuntu ships 18.
    if command -v node >/dev/null && (( $(node -p 'process.versions.node.split(".")[0]') >= 20 )); then
        return
    fi
    step "Node.js 22 (NodeSource)"
    install -d -m 755 /etc/apt/keyrings
    curl -fsSL https://deb.nodesource.com/gpgkey/nodesource-repo.gpg.key \
        | gpg --dearmor --yes -o /etc/apt/keyrings/nodesource.gpg
    echo "deb [signed-by=/etc/apt/keyrings/nodesource.gpg] https://deb.nodesource.com/node_22.x nodistro main" \
        > /etc/apt/sources.list.d/nodesource.list
    apt-get update -q
    apt-get install -y -q nodejs
}

create_database_and_env() {
    step "PostgreSQL database"
    systemctl enable --quiet --now postgresql
    local env_file=$APP_DIR/.env

    if [[ ! -f $env_file ]]; then
        # A new .env gets a new database password; secrets are never printed.
        local password token role_exists
        password=$(openssl rand -hex 24)
        token=$(openssl rand -hex 32)
        role_exists=$(runuser -u postgres -- psql -tAc "SELECT 1 FROM pg_roles WHERE rolname = '$DB_USER'")
        if [[ $role_exists == 1 ]]; then
            runuser -u postgres -- psql -q <<< "ALTER ROLE $DB_USER WITH LOGIN PASSWORD '$password';"
        else
            runuser -u postgres -- psql -q <<< "CREATE ROLE $DB_USER WITH LOGIN PASSWORD '$password';"
        fi

        step "Writing $env_file (secrets stay in this file only)"
        install -m 600 -o "$APP_USER" -g "$APP_USER" "$APP_DIR/.env.example" "$env_file"
        sed -i \
            -e "s|^DATABASE_URL=.*|DATABASE_URL=postgresql+psycopg://$DB_USER:$password@127.0.0.1:5432/$DB_NAME|" \
            -e "s|^INTERNAL_API_TOKEN=.*|INTERNAL_API_TOKEN=$token|" \
            -e "s|^FRONTEND_ORIGIN=.*|FRONTEND_ORIGIN=|" \
            -e "s|^# Copy these settings into the existing project .env.*|# TalentScout settings on this server. Keep this file private (mode 600).|" \
            "$env_file"
    fi

    local db_exists
    db_exists=$(runuser -u postgres -- psql -tAc "SELECT 1 FROM pg_database WHERE datname = '$DB_NAME'")
    [[ $db_exists == 1 ]] || runuser -u postgres -- createdb -O "$DB_USER" "$DB_NAME"
}

configure_firewall() {
    if [[ ${SKIP_FIREWALL:-0} == 1 ]]; then
        echo "Leaving the firewall alone (SKIP_FIREWALL=1)."
        return
    fi
    step "Firewall: only SSH is reachable from outside"
    # Allow whatever port(s) sshd really uses, so enabling ufw cannot lock you out.
    local ports
    ports=$(sshd -T 2>/dev/null | awk '/^port / {print $2}')
    for port in ${ports:-22}; do
        ufw allow "$port/tcp" >/dev/null
    done
    ufw --force enable >/dev/null
    ufw status
}

main "$@"

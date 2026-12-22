#!/usr/bin/env bash
# Nightly PostgreSQL backup, run by cron as root (setup.sh installs it as
# /usr/local/sbin/talentscout-backup). Dumps hold candidates' personal data,
# so they stay on this server, readable by root only, for 14 days.
set -euo pipefail
umask 077

BACKUP_DIR=/var/backups/talentscout
KEEP_DAYS=14

install -d -m 700 "$BACKUP_DIR"
target="$BACKUP_DIR/talentscout-$(date +%Y%m%d-%H%M).dump"
runuser -u postgres -- pg_dump --format=custom talentscout > "$target.partial"
mv "$target.partial" "$target"
find "$BACKUP_DIR" -name 'talentscout-*.dump' -mtime +"$KEEP_DAYS" -delete

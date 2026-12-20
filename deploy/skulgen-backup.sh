#!/usr/bin/env bash
# SkulGen's nightly backup: the database, the uploaded files and the server settings needed to bring
# SkulGen back on a new machine. Installed as /usr/local/sbin/skulgen-backup (root, 0700) and run by
# skulgen-backup.service every night. It reads only SkulGen's own database, files and settings, and
# writes only under /var/backups/skulgen - never anything belonging to the other sites on this server.
#
# Each night makes /var/backups/skulgen/<UTC time>/ holding:
#   skulgen.dump      the whole `skulgen` database (pg_dump custom format, compressed)
#   media.tar.gz      everything schools uploaded (/opt/skulgen/backend/media)
#   config.tar.gz     .env (secrets), the nginx site, the skulgen systemd units, this script
#   manifest.txt      what is in it, and the backend version it came from
#   SHA256SUMS        to prove later that nothing in it changed
# Kept: every night for 14 days, Sundays for 8 weeks, the 1st of each month for 6 months.
# How to restore: deploy/README.md, "Backups".
set -Eeuo pipefail
umask 077

BACKUP_ROOT=${SKULGEN_BACKUP_ROOT:-/var/backups/skulgen}
APP_DIR=/opt/skulgen/backend
MEDIA_DIR=$APP_DIR/media
DATABASE=skulgen
# The disk is shared with other sites: never leave less than this free.
MIN_FREE_GB=${SKULGEN_BACKUP_MIN_FREE_GB:-20}
KEEP_DAILY_DAYS=14
KEEP_WEEKLY_DAYS=56
KEEP_MONTHLY_DAYS=183

log() { echo "skulgen-backup: $*"; }
fail() { log "FAILED: $*"; exit 1; }

# Runs a PostgreSQL client as the `postgres` user (peer login over the local socket) - no password
# is read or stored for this. No PAM session, so it works inside the hardened unit.
as_postgres() {
    (cd / && HOME=/var/lib/pgsql setpriv --reuid=postgres --regid=postgres --init-groups -- "$@")
}

# Deletes old backups: keeps every one younger than 14 days, Sunday ones younger than 8 weeks and
# 1st-of-the-month ones younger than 6 months. $1 the backup folder, $2 "now" in seconds (UTC).
prune() {
    local root=$1 now=$2 dir name day when age
    for dir in "$root"/2*Z; do
        [[ -d $dir ]] || continue
        name=${dir##*/}
        day=${name:0:8}
        [[ $day =~ ^[0-9]{8}$ ]] || continue
        when=$(date -u -d "$day" +%s) || continue
        age=$(( (now - when) / 86400 ))
        (( age < KEEP_DAILY_DAYS )) && continue
        (( age < KEEP_WEEKLY_DAYS )) && [[ $(date -u -d "$day" +%u) == 7 ]] && continue
        (( age < KEEP_MONTHLY_DAYS )) && [[ ${day:6:2} == 01 ]] && continue
        rm -rf -- "$dir"
        log "removed old backup $name"
    done
}

# The half-made backup a failed run leaves behind; global, because the EXIT trap that removes it runs
# after main() has returned.
work=""

main() {
    local stamp final
    stamp=$(date -u +%Y%m%dT%H%M%SZ)
    work="$BACKUP_ROOT/.in-progress-$stamp"
    final="$BACKUP_ROOT/$stamp"
    trap '[[ -n $work ]] && rm -rf -- "$work"' EXIT
    trap 'fail "step failed at line $LINENO: $BASH_COMMAND"' ERR

    mkdir -p "$BACKUP_ROOT"
    chmod 700 "$BACKUP_ROOT"
    # What a run that died part-way left behind is never a backup.
    find "$BACKUP_ROOT" -mindepth 1 -maxdepth 1 -type d -name '.in-progress-*' -exec rm -rf -- {} +

    local db_bytes media_bytes free_bytes need floor
    db_bytes=$(as_postgres psql -XtAc "select pg_database_size('$DATABASE')")
    media_bytes=$(du -sb "$MEDIA_DIR" | cut -f1)
    free_bytes=$(df -B1 --output=avail "$BACKUP_ROOT" | tail -1 | tr -d ' ')
    need=$(( (db_bytes + media_bytes) * 2 ))
    floor=$(( MIN_FREE_GB * 1024 * 1024 * 1024 ))
    if (( free_bytes - need < floor )); then
        fail "not enough free disk: $(( free_bytes / 1024 / 1024 )) MB free, this backup may need $(( need / 1024 / 1024 )) MB and ${MIN_FREE_GB} GB must stay free for the other sites"
    fi

    mkdir "$work"

    log "database"
    as_postgres pg_dump --format=custom --compress=6 "$DATABASE" > "$work/skulgen.dump"
    local tables
    tables=$(pg_restore --list "$work/skulgen.dump" | grep -c " TABLE DATA ") || true
    (( tables > 20 )) || fail "the database dump holds only $tables tables' data"

    log "uploaded files"
    tar -C "$APP_DIR" -czf "$work/media.tar.gz" media
    local files
    files=$(tar -tzf "$work/media.tar.gz" | grep -vc '/$') || true

    log "server settings"
    local config=(opt/skulgen/backend/.env etc/nginx/conf.d/skulgen.conf usr/local/sbin/skulgen-backup)
    local unit
    for unit in /etc/systemd/system/skulgen-*.service /etc/systemd/system/skulgen-*.timer; do
        [[ -f $unit ]] && config+=("${unit#/}")
    done
    tar -C / -czf "$work/config.tar.gz" "${config[@]}"
    tar -tzf "$work/config.tar.gz" > /dev/null

    {
        echo "SkulGen backup $stamp"
        echo "backend commit: $(git -c safe.directory="$APP_DIR" -C "$APP_DIR" rev-parse --short HEAD 2>/dev/null || echo unknown)"
        echo "database: $DATABASE, $(( db_bytes / 1024 )) KB live, $tables tables with data"
        echo "uploaded files: $files"
        echo "settings: ${config[*]}"
        du -b "$work"/skulgen.dump "$work"/media.tar.gz "$work"/config.tar.gz | sed "s#$work/##"
    } > "$work/manifest.txt"
    (cd "$work" && sha256sum skulgen.dump media.tar.gz config.tar.gz manifest.txt > SHA256SUMS)

    mv -- "$work" "$final"
    ln -sfn -- "$stamp" "$BACKUP_ROOT/latest"
    log "done: $final ($(du -sh "$final" | cut -f1); $tables tables, $files uploaded files)"

    prune "$BACKUP_ROOT" "$(date -u +%s)"
}

if [[ ${BASH_SOURCE[0]} == "$0" ]]; then
    main "$@"
fi

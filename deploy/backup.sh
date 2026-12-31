#!/usr/bin/env bash
# Runs in the "backup" container. By hand: docker compose exec backup bash /backup.sh
# Saves the database, pictures, receipts and .env, then proves the database copy can be restored.
# After that it makes a second copy for the panel: without .env, sessions and cache.
# Course videos are not included: keep the original files yourself.
#
#   backup.sh loop    every night at 03:30, and a panel copy when the panel asks for one
#   backup.sh wait    only when the panel asks (staging)
#   backup.sh         now: the full backup and a panel copy
#   backup.sh asked   now: only a panel copy
set -euo pipefail
umask 077
KEEP=14; KEEP_NIGHT=5; KEEP_OTHER=3  # panel copies are kept shorter, to save disk space
MIN_FREE=$((10 * 1024 * 1024 * 1024))
PANEL=/backups/panel; FLAG=/requests/backup; STAMP=/backups/.asked
MODE="${1:-hand}"

# For the panel: how the last run went. $1 ok, failed or running, $2 one word for the reason.
say() {
    # Writable for the group of the operator (10001), which keeps its own backups there.
    mkdir -p "$PANEL"; chown "$(stat -c %u /backups):10001" "$PANEL"; chmod 775 "$PANEL"
    printf '{"state":"%s","reason":"%s","time":%s}\n' "$1" "${2:-}" "$(date +%s)" > /backups/.status
    chmod 644 /backups/.status; chown --reference=/backups /backups/.status
    mv /backups/.status "$PANEL/status.json"
}

if [ "$MODE" = loop ] || [ "$MODE" = wait ]; then
    trap 'exit 0' TERM INT
    if grep -qs '"running"' "$PANEL/status.json"; then say failed stopped; fi
    night() { echo $(( $(date +%s) + ($(date -d '03:30' +%s) - $(date +%s) + 86399) % 86400 + 1 )); }
    DUE=$(night)
    while true; do
        sleep 20 & wait $!
        if [ "$MODE" = loop ] && [ "$(date +%s)" -ge "$DUE" ]; then
            DUE=$(night)
            bash "$0" night || echo "BACKUP FAILED" >&2
        elif [ -e "$FLAG" ] || [ -L "$FLAG" ]; then
            bash "$0" asked || echo "THE BACKUP FOR THE PANEL FAILED" >&2
        fi
    done
fi
# Shared with the operator, which holds it while a restore changes the database.
LOCK=/locks/backup.lock; [ -d /locks ] || LOCK=/backups/.lock
exec 9>>"$LOCK"; flock -w 600 9 || { echo "a backup or a restore is still running" >&2; exit 1; }
rm -rf /backups/.work.*  # left behind by a run that was killed; nobody else works while we hold the lock

if [ "$MODE" = asked ]; then
    # Only the existence of the flag counts, never what is in it.
    rm -rf -- "$FLAG"
    if [ -n "$(find "$STAMP" -mmin -55 2>/dev/null)" ]; then echo "asked again within the hour, nothing done"; exit 0; fi
    touch "$STAMP"
fi

DAY=$(date +%Y-%m-%d-%H%M%S)
NAME=tetracms-$DAY
CHECK=restore_check
WORK="$(mktemp -d /backups/.work.XXXXXX)"
REASON=""; DONE=""; SAFE=""
finish() {
    rm -rf "$WORK"; dropdb --if-exists $CHECK 2>/dev/null || true
    [ -n "$DONE" ] || say failed "$REASON" || true
    if [ -z "$DONE" ] && [ -n "$SAFE" ]; then echo "the full backup is there, but the copy for the panel failed" >&2; exit 0; fi
}
trap finish EXIT
say running || true

# A backup that was never restored is only a hope. Restored as the user of the site: what runs inside the data must not run as the
# owner of the database server.
prove() {
    dropdb --if-exists $CHECK
    createdb -O tetracms -T template0 -E UTF8 $CHECK
    PGPASSWORD="$APP_PASSWORD" pg_restore -U tetracms --exit-on-error --no-owner -d $CHECK "$1"
    RESTORED="$(PGPASSWORD="$APP_PASSWORD" psql -U tetracms -tA -d $CHECK -c "SELECT (SELECT count(*) FROM academy_user), (SELECT count(*) FROM academy_article)")"
    [[ "$RESTORED" =~ ^[0-9]+\|[0-9]+$ ]] || { echo "restore check failed: $RESTORED" >&2; REASON=check; exit 1; }
}

if [ "$MODE" != asked ]; then
    pg_dump -Fc tetracms > "$WORK/database.dump"
    cp /env "$WORK/env"
    prove "$WORK/database.dump"
    tar -czf "$WORK/$NAME.tar.gz" -C "$WORK" database.dump env -C /data media receipts
    tar -tzf "$WORK/$NAME.tar.gz" >/dev/null
    chown --reference=/backups "$WORK/$NAME.tar.gz"
    mv "$WORK/$NAME.tar.gz" /backups/
    SAFE=1  # from here on nothing may turn this run into a failed one: not an update, not the night
    ls -1t /backups/tetracms-*.tar.gz | tail -n +$((KEEP + 1)) | xargs -r rm --
    echo "backup ok: $NAME.tar.gz (users|articles = $RESTORED)"
    rm "$WORK/database.dump" "$WORK/env"
fi

# The copy for the panel. When it fails the panel says so.
FREE=$(df -B1 --output=avail /backups | tail -1)
NEEDED=$(( $(du -sb /data/media | cut -f1) + $(du -sb /data/receipts | cut -f1) ))
if [ $((FREE - NEEDED)) -lt $MIN_FREE ]; then
    echo "no copy for the panel: less than 10 GB would stay free" >&2
    REASON=space
    exit 1
fi
COPY=panel-$DAY-$MODE.tar.gz
# A session in a stolen copy would be a logged-in superuser.
pg_dump -Fc --exclude-table-data=django_session --exclude-table-data=cache_table tetracms > "$WORK/database.dump"
prove "$WORK/database.dump"
tar -czf "$WORK/$COPY" -C "$WORK" database.dump -C /data media receipts
tar -tzf "$WORK/$COPY" >/dev/null
# Readable for the web container; on the server the folder "backups" around it is closed to others.
chmod 644 "$WORK/$COPY"; chown --reference=/backups "$WORK/$COPY"
mv "$WORK/$COPY" "$PANEL/"
keep() { ls -1t "${@:2}" 2>/dev/null | tail -n +$(($1 + 1)) | xargs -r rm -- || true; }
keep $KEEP_NIGHT "$PANEL"/panel-*-night.tar.gz
keep $KEEP_OTHER "$PANEL"/panel-*-hand.tar.gz "$PANEL"/panel-*-asked.tar.gz
DONE=1
say ok
echo "panel copy ok: $COPY (users|articles = $RESTORED)"

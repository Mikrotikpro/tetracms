#!/usr/bin/env bash
# Puts a backup of backups/ back. Everything that happened on the site after that backup is replaced.
#   bash restore.sh backups/tetracms-....tar.gz
# A backup from another server or from outside: restore it in the panel instead, which treats it as untrusted.
set -euo pipefail
FILE="$(readlink -f "${1:?Usage: bash restore.sh BACKUP.tar.gz}")"
cd "$(dirname "$(readlink -f "$0")")"
. deploy/common.sh
tar -tzf "$FILE" database.dump >/dev/null
read -rp "Replace the site with $(basename "$FILE")? Type YES: " ANSWER
[ "$ANSWER" = YES ] || exit 1
# Unpacked before the new backup, because that one may rotate this very file away.
WORK="$(mktemp -d)"; trap 'rm -rf "$WORK"' EXIT
tar -xzf "$FILE" -C "$WORK" database.dump media receipts
docker compose stop operator
# Whatever fails from here on, the site and the operator are not left standing.
trap 'rm -rf "$WORK"; docker compose start web operator >/dev/null 2>&1 || true' EXIT
echo "Saving the current state first"
if ! docker compose exec -T backup bash /backup.sh; then
    read -rp "The current state could NOT be saved. Continue anyway? Type YES: " ANSWER
    [ "$ANSWER" = YES ] || exit 1
fi
pg() { docker compose exec -T -u postgres db "$@"; }
# As the user of the site, never as the owner of the database server: what runs inside the file must not get further.
site_sql() { pg psql -U tetracms -v ON_ERROR_STOP=1 "$@"; }
pg dropdb --if-exists tetracms_new
pg createdb -O tetracms -T template0 -E UTF8 tetracms_new
pg pg_restore -U tetracms --exit-on-error --no-owner -d tetracms_new < "$WORK/database.dump"
# Otherwise a session that was stolen and closed since then would work again.
site_sql -d tetracms_new -qc "TRUNCATE django_session, cache_table"
# No backup may hold the database while it changes its name (the nightly one and the panel's copies take the same lock).
mkdir -p locks
exec 8>>locks/backup.lock
flock -w 600 8 || { echo "A backup is still running. Nothing was changed; try again later." >&2; exit 1; }
docker compose stop web
OLD=tetracms_old_$(date +%s)
rename() { pg psql -v ON_ERROR_STOP=1 -d postgres -qc "ALTER DATABASE $1 RENAME TO $2"; }
rename tetracms "$OLD" || { echo "The database could not be renamed. Nothing was changed; the site is started again." >&2; exit 1; }
rename tetracms_new tetracms || {
    rename "$OLD" tetracms
    echo "The restored database could not take its place. The one from before is back." >&2; exit 1
}
docker compose run --rm --no-deps -T web python manage.py migrate --noinput </dev/null ||
    echo "WARNING: the database could not be brought up to the present code. Install the code from the time of the backup." >&2
docker compose start web
tar -cf - -C "$WORK" media receipts | docker compose exec -T web tar -xf - -C /data --no-same-owner
echo "Done. Everybody has to log in again. The previous database is still there as $OLD. .env was not changed; the backup holds the saved one as 'env'."
echo "If this restore follows a break-in: change all passwords, and check in the panel who has access."

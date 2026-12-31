#!/usr/bin/env bash
# First install, on an empty Linux server with Docker and the Compose plugin. Run in the folder of tetracms, as a user who may use Docker:
#   bash install.sh                  the wizard opens through an SSH tunnel
#   bash install.sh example.com      the wizard opens at https://example.com (its DNS must point to this server already)
# It makes all keys and passwords, then waits while you finish in the browser. It can be run again: an existing .env is kept.
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"
. deploy/common.sh
for tool in docker openssl flock; do command -v "$tool" >/dev/null || { echo "Please install '$tool' first." >&2; exit 1; }; done
docker compose version >/dev/null || { echo "Please install the Docker Compose plugin first." >&2; exit 1; }
NAME='^[a-z0-9]([a-z0-9.-]*[a-z0-9])?$'
ASKED="${1:-}"
[ -z "$ASKED" ] || [[ "$ASKED" =~ $NAME ]] || { echo "Give the domain alone, like example.com." >&2; exit 1; }

setting() { sed -i "s#^$1=.*#$1=$2#" .env; }
domain_is() { setting DOMAIN "$1"; setting ALLOWED_HOSTS "$1"; setting SITE_URL "https://$1"; }

if [ ! -f .env ]; then
    if docker volume inspect tetracms_db_data >/dev/null 2>&1; then
        echo ".env is missing, but there is a database of an earlier install. Put the old .env back first." >&2; exit 1
    fi
    (
        umask 077
        sed -e "s/^SECRET_KEY=.*/SECRET_KEY=$(openssl rand -hex 40)/" \
            -e "s/^DB_PASSWORD=.*/DB_PASSWORD=$(openssl rand -hex 24)/" \
            -e "s/^DB_OWNER_PASSWORD=.*/DB_OWNER_PASSWORD=$(openssl rand -hex 24)/" \
            -e "s/^OPERATOR_DB_PASSWORD=.*/OPERATOR_DB_PASSWORD=$(openssl rand -hex 24)/" .env.example > .env.new
        mv .env.new .env
    )
    domain_is "${ASKED:-localhost}"
fi
prepare_folders
docker compose build
own_folders
docker compose up -d --wait db
operator_role
migrate_site

accounts() { docker compose exec -T -u postgres db psql -U tetracms -d tetracms -tAc 'SELECT count(*) FROM academy_user WHERE is_superuser'; }
if [ "$(accounts)" != 0 ]; then
    echo "An administrator exists: the setup wizard stays closed."
    docker compose up -d --wait
    docker compose ps
    exit 0
fi

[ -z "$ASKED" ] || domain_is "$ASKED"
rm -rf setup; mkdir setup
# What the wizard shows about this server.
{
    memory=$(awk '/MemTotal/ {print int($2 / 1024)}' /proc/meminfo 2>/dev/null || echo 0)
    [ "$memory" -ge 1800 ] && echo "ok حافظهٔ سرور: $memory مگابایت" || echo "warn حافظهٔ سرور کم است ($memory مگابایت؛ دست‌کم ۲ گیگابایت)"
    disk=$(df -Pm . | awk 'NR == 2 {print $4}')
    [ "$disk" -ge 10000 ] && echo "ok فضای آزاد: $((disk / 1024)) گیگابایت" || echo "warn فضای آزاد کم است ($disk مگابایت؛ دست‌کم ۱۰ گیگابایت)"
    if command -v ss >/dev/null; then
        for port in 80 443; do
            ss -Hltn "sport = :$port" | grep -q . && echo "warn درگاه $port را برنامهٔ دیگری گرفته است" || echo "ok درگاه $port آزاد است"
        done
    fi
} > setup/host.txt
# The wizard's user writes here; the folder stays ours.
docker run --rm --network none --user 0 --cap-drop ALL --cap-add CHOWN --cap-add FOWNER -v "$PWD/setup:/setup" tetracms-web \
    sh -c 'chgrp site /setup && chmod 775 /setup'

SETUP_CODE="$(openssl rand -hex 8)"
SETUP_HTTPS=""; [ -z "$ASKED" ] || SETUP_HTTPS=1
export SETUP_CODE SETUP_HTTPS
remove_wizard() {
    docker compose --profile setup rm -sf setup >/dev/null 2>&1 || true
    [ -z "$SETUP_HTTPS" ] || docker compose rm -sf caddy >/dev/null 2>&1 || true
}
trap remove_wizard EXIT
docker compose --profile setup up -d setup
[ -z "$SETUP_HTTPS" ] || UPSTREAM=setup:8000 docker compose up -d --no-deps caddy
echo
echo "================================================================"
if [ -n "$SETUP_HTTPS" ]; then
    echo "Open in your browser:   https://$ASKED/"
else
    echo "On YOUR OWN computer open a new terminal and run (keep it open):"
    echo "    ssh -L 8080:127.0.0.1:${SETUP_PORT:-8080} USER@THIS-SERVER"
    echo "Then open in your browser:   http://localhost:8080/"
fi
echo "Setup code:   $SETUP_CODE"
echo "================================================================"
echo "Waiting for you to finish in the browser (Ctrl+C stops; run install.sh again for a new code)..."
for _ in $(seq 1440); do [ -f setup/done.env ] && break; sleep "${SETUP_POLL:-5}"; done
[ -f setup/done.env ] || { echo "Two hours passed without finishing. Run install.sh again." >&2; exit 1; }

answer() { sed -n "s/^$1=//p" setup/done.env | head -n 1; }
DOMAIN="$(answer DOMAIN)"; PARTS="$(answer PARTS)"; ZONE="$(answer TZ)"
[[ "$DOMAIN" =~ $NAME ]] && [[ "$ZONE" =~ ^[A-Za-z0-9_+/-]+$ ]] && { [ -z "$PARTS" ] || [ "$PARTS" = "education sales" ]; } ||
    { echo "The wizard left an answer that cannot be used." >&2; exit 1; }
domain_is "$DOMAIN"; setting CMS_PARTS "$PARTS"; setting TZ "$ZONE"
sleep "${SETUP_POLL:-5}"  # the browser gets its last page
trap - EXIT
remove_wizard
rm -rf setup
unset SETUP_CODE SETUP_HTTPS
[ -z "$PARTS" ] || migrate_site
docker compose up -d --wait
echo "== The first backup"
docker compose exec -T backup bash /backup.sh || echo "The first backup failed. See: docker compose logs backup" >&2
docker compose ps
echo
echo "Done. Panel: https://$DOMAIN/$(sed -n 's/^ADMIN_PATH=//p' .env)/"
echo "Keep a copy of .env somewhere safe, and copy backups/ away from this server regularly."

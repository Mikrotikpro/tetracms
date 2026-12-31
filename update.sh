#!/usr/bin/env bash
# After the files of a new version have replaced the old ones in this folder (.env, backups and videos stay):
#   bash update.sh
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"
. deploy/common.sh
[ -f .env ] || { echo "Nothing is installed here. Run install.sh." >&2; exit 1; }
prepare_folders
echo "== Backup before the update"
docker compose up -d --wait backup
docker compose exec -T backup bash /backup.sh
# For rollback.sh: the images that run now.
for image in tetracms-web tetracms-nginx; do docker image tag "$image" "$image:previous"; done
# Newer base images with their security fixes: PostgreSQL, Caddy here, nginx and Python while building.
docker compose pull db caddy backup
docker compose build --pull
own_folders
docker compose up -d --wait db
operator_role
docker compose stop operator
trap 'docker compose start operator >/dev/null 2>&1 || true' EXIT
migrate_site
trap - EXIT
docker compose up -d --wait
docker compose restart backup caddy
docker compose ps

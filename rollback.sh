#!/usr/bin/env bash
# The program of the version before update.sh runs again. The database stays as it is (updates only add to it), so nothing written
# since is lost. To take the data back too, use restore.sh with the backup made before the update.
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"
. deploy/common.sh
for image in tetracms-web tetracms-nginx; do
    docker image inspect "$image:previous" >/dev/null 2>&1 || { echo "No earlier version is kept here." >&2; exit 1; }
done
for image in tetracms-web tetracms-nginx; do docker image tag "$image:previous" "$image"; done
docker compose up -d --no-build --wait
docker compose ps
echo "The version before runs. Do not run update.sh with the same files again."

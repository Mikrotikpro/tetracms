# Sourced by install.sh, update.sh, rollback.sh and restore.sh, which stand in the folder of the site.
unset COMPOSE_FILE COMPOSE_PROJECT_NAME COMPOSE_PROFILES COMPOSE_ENV_FILES DB_PASSWORD DB_OWNER_PASSWORD DOMAIN TZ
# One at a time.
exec 9>.deploy.lock
flock -n 9 || { echo "An install, update or restore is still running here." >&2; exit 1; }

prepare_folders() {
    mkdir -p videos/uploads backups/panel locks incoming
    chmod 700 backups; chmod 755 backups/panel
    touch locks/backup.lock
}

# The site runs as its own user without rights over files; Docker gives the folders to it, so no sudo is needed.
own_folders() {
    docker run --rm --network none --user 0 --cap-drop ALL --cap-add CHOWN -v "$PWD/videos/uploads:/uploads" tetracms-web chown site:site /uploads
    docker run --rm --network none --user 0 --cap-drop ALL --cap-add CHOWN --cap-add FOWNER -v "$PWD/backups/panel:/panel" tetracms-web \
        sh -c 'chgrp site /panel && chmod 775 /panel'
}

# The role of the operator. The password goes in through the input: other users of this server can read commands.
operator_role() {
    { printf '\\set operator cms_operator\n\\set web tetracms\n\\set pass %s\n' "$(sed -n 's/^OPERATOR_DB_PASSWORD=//p' .env)"
        cat deploy/operator-init.sql; } | docker compose exec -T -u postgres db psql -v ON_ERROR_STOP=1 -q -d postgres >/dev/null
}

migrate_site() {
    docker compose run --rm --no-deps -T web python manage.py migrate --noinput </dev/null
    docker compose run --rm --no-deps -T web python manage.py createcachetable </dev/null
    docker compose run --rm --no-deps -T web python manage.py check --deploy --fail-level ERROR </dev/null
}

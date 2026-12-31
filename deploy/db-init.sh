#!/bin/bash
# First start only. The site gets its own database user, not the owner of the database server.
set -e
psql -v ON_ERROR_STOP=1 -U postgres -v pass="$APP_PASSWORD" <<'SQL'
CREATE ROLE tetracms LOGIN PASSWORD :'pass';
CREATE DATABASE tetracms OWNER tetracms ENCODING 'UTF8' TEMPLATE template0;
SQL

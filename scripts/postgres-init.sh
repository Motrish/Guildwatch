#!/usr/bin/env bash
# The official image sources this once during initialization of an empty cluster.
(
    set -euo pipefail
    export GW_PASSWORD
    GW_PASSWORD=$(cat /run/db-secrets/app)
    psql -X -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<'SQL'
\getenv app_password GW_PASSWORD
CREATE ROLE guildwatch LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD :'app_password';
ALTER DATABASE guildwatch OWNER TO guildwatch;
SQL
)

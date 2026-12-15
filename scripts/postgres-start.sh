#!/usr/bin/env bash
# Only this container sees the bootstrap administrator credential.
set -euo pipefail
umask 077
for role in admin app; do
    file="/run/db-secrets/$role"
    if [[ ! -s "$file" ]]; then
        if [[ -s "$PGDATA/PG_VERSION" ]]; then
            echo "Missing database credentials for existing cluster. Restore the matching secrets volume." >&2
            exit 1
        fi
        od -An -N32 -tx1 /dev/urandom | tr -d ' \n' > "$file.tmp"
        chown postgres:postgres "$file.tmp"
        chmod 0400 "$file.tmp"
        mv -f "$file.tmp" "$file"
    fi
    grep -Eq '^[0-9a-f]{64}$' "$file" || { echo "Invalid database credentials" >&2; exit 1; }
done
printf 'postgresql://guildwatch:%s@postgres/guildwatch\n' "$(cat /run/db-secrets/app)" > /run/guildwatch/url.tmp
chown 10001:10001 /run/guildwatch/url.tmp
chmod 0400 /run/guildwatch/url.tmp
mv -f /run/guildwatch/url.tmp /run/guildwatch/url
umask 022
exec /usr/local/bin/docker-entrypoint.sh postgres

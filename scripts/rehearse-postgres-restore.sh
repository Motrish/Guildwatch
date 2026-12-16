#!/usr/bin/env bash
# Database-only recovery rehearsal. Never uses the deployment's Compose project.
set -euo pipefail
umask 077
if [[ $# != 1 || ! -f "$1" || ! -r "$1" || ! -s "$1" ]]; then
    echo 'Usage: bash scripts/rehearse-postgres-restore.sh TRUSTED_BACKUP.dump' >&2
    exit 2
fi
archive=$1
# Host backups/rehearsals must not silently target another Docker daemon.
if [[ -n "${DOCKER_HOST:-}" || ( -n "${DOCKER_CONTEXT:-}" && "$DOCKER_CONTEXT" != default ) || "$(docker context show 2>/dev/null)" != default ]]; then
    echo 'Nonlocal Docker context refused' >&2
    exit 1
fi
container=
name_args=()
if [[ -n "${GUILDWATCH_RECOVERY_CONTAINER:-}" ]]; then
    [[ "$GUILDWATCH_RECOVERY_CONTAINER" =~ ^guildwatch-recovery-[a-f0-9]{32}$ ]] || exit 2
    name_args=(--name "$GUILDWATCH_RECOVERY_CONTAINER")
fi
stage=preflight
cleanup() {
    local rc=$?
    trap - EXIT
    if [[ -n "$container" ]] && ! docker rm -fv "$container" >/dev/null 2>&1; then
        echo 'FAIL: could not remove the disposable recovery container; inspect label org.guildwatch.recovery=disposable' >&2
        rc=1
    fi
    if (( rc != 0 )); then
        printf 'FAIL: recovery stage %s\n' "$stage" >&2
    fi
    exit "$rc"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
# No database URL, production volume, bind mount, host port, or network access.
# Use the locally reviewed major version; do not silently pull an image.
image=$(docker image inspect --format '{{.Id}}' postgres:17 2>/dev/null)
[[ "$image" =~ ^sha256:[0-9a-f]{64}$ ]]
started=$(date +%s%3N)
utc=$(date -u +%FT%TZ)
stage=create
# An ephemeral random bootstrap password, not a deployment credential.
# Export only for the docker create invocation; never print the password.
password=$(python3 -c 'import secrets; print(secrets.token_hex(32))')
container=$(POSTGRES_PASSWORD="$password" docker create --pull=never --network none "${name_args[@]}" \
    --memory 512m --memory-swap 512m --cpus 0.5 --pids-limit 128 --log-driver none \
    --label org.guildwatch.recovery=disposable --env POSTGRES_PASSWORD \
    "$image" 2>/dev/null)
unset password
[[ "$container" =~ ^[0-9a-f]{64}$ ]]
stage=start
docker start "$container" >/dev/null 2>&1
# The entrypoint's temporary initialization server has no TCP listener.
ready=0
for ((i=0; i<90; i++)); do
    if docker exec "$container" pg_isready -h 127.0.0.1 -U postgres >/dev/null 2>&1; then
        ready=1
        break
    fi
    sleep 1
done
[[ "$ready" == 1 ]]
stage=initialize
docker exec "$container" psql -X -v ON_ERROR_STOP=1 -U postgres -d postgres \
    -c 'CREATE ROLE guildwatch LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE' >/dev/null 2>&1
docker exec "$container" createdb -U postgres -O guildwatch guildwatch >/dev/null 2>&1
stage=restore
restore_started=$(date +%s%3N)
docker exec -i "$container" pg_restore --single-transaction --exit-on-error \
    -U guildwatch -d guildwatch < "$archive" >/dev/null 2>&1
restore_finished=$(date +%s%3N)
stage=verify
tables=$(docker exec "$container" psql -X -v ON_ERROR_STOP=1 -U guildwatch -d guildwatch \
    -Atqc "SELECT count(*) FROM pg_tables WHERE schemaname='public'" 2>/dev/null)
[[ "$tables" =~ ^[1-9][0-9]*$ ]]
verified=$(docker exec "$container" psql -X -v ON_ERROR_STOP=1 -U guildwatch -d guildwatch \
    -Atqc "SELECT (SELECT count(*) FROM guildwatch_schema_versions)>0 AND EXISTS (SELECT 1 FROM portal_config WHERE name='session_secret') AND NOT EXISTS (SELECT 1 FROM pg_index WHERE NOT indisvalid) AND NOT (SELECT rolsuper FROM pg_roles WHERE rolname=current_user)" 2>/dev/null)
[[ "$verified" == t ]]
# Read all public tables as the application role; never return contents or counts.
docker exec -i "$container" psql -X -v ON_ERROR_STOP=1 -U guildwatch -d guildwatch -At >/dev/null 2>&1 <<'SQL'
SELECT format('SELECT count(*) FROM %I.%I', schemaname, tablename)
FROM pg_tables WHERE schemaname='public' ORDER BY tablename;
\gexec
SQL
finished=$(date +%s%3N)
stage=cleanup
docker rm -fv "$container" >/dev/null 2>&1
container=
printf 'PASS: isolated PostgreSQL database restore utc=%s archive_bytes=%s tables_read=%s restore_ms=%s database_recovery_ms=%s\n' \
    "$utc" "$(stat -Lc %s -- "$archive")" "$tables" \
    "$((restore_finished-restore_started))" "$((finished-started))"
echo 'Database-only rehearsal; application usability, source parity, off-host retrieval and incident RPO/RTO are not established.'

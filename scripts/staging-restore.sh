#!/usr/bin/env bash
# Run from the reviewed candidate checkout, independently of the live checkout.
set -euo pipefail
umask 077
fail() { printf '%s\n' "$1" >&2; exit 1; }
[[ $# == 2 && -n "$2" ]] || fail 'Usage: bash scripts/staging-restore.sh --backup FILE | --compose DIRECTORY'
case "$1" in
  --backup)
    [[ -f "$2" && -s "$2" && -r "$2" && ! -L "$2" ]] || fail 'Provide a readable standalone SQLite backup.'
    for suffix in -wal -shm -journal; do
      [[ ! -e "$2$suffix" ]] || fail 'Use a closed SQLite backup without journal or WAL files.'
    done
    ;;
  --compose) [[ -d "$2" ]] || fail 'Provide the running Compose project directory.' ;;
  *) fail 'Expected --backup or --compose.' ;;
esac
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
revision=$(git -C "$root" rev-parse --verify HEAD)
# A remote daemon would take a local backup off the operator's host.
endpoint=$(docker context inspect --format '{{.Endpoints.docker.Host}}')
[[ "$endpoint" == unix://* && "${DOCKER_HOST:-unix://}" == unix://* ]] || fail 'Use a local Docker socket.'
args=(--rm --init --network none --read-only --cap-drop ALL --security-opt no-new-privileges
      --pids-limit 128 --cpus 2 --memory 2g --log-driver none
      --mount type=volume,destination=/scratch --tmpfs /tmp:rw,noexec,nosuid,nodev,size=64m)
if [[ "$1" == --compose ]]; then
    id=$(cd -- "$2" && docker compose ps -q guildwatch)
    [[ "$id" =~ ^[a-f0-9]{12,64}$ ]] || fail 'Expected one running Guildwatch web container.'
    # Do not dump container configuration or secrets into the report.
    docker exec "$id" python -I -B -c '
import os, sys
def setting(key, default=""):
    return os.getenv("GUILDWATCH_"+key) or os.getenv("GUILDSYNC_"+key) or default
sys.exit(0 if setting("DB_BACKEND","sqlite")=="sqlite" and setting("DB","/data/calendar.db")=="/data/calendar.db"
         and not setting("DATABASE_URL") and not setting("DATABASE_URL_FILE") else 1)
' || fail 'Expected the default SQLite deployment. Use --backup for a custom path.'
    volume=$(docker inspect --format '{{range .Mounts}}{{if and (eq .Destination "/data") (eq .Type "volume")}}{{.Name}}{{end}}{{end}}' "$id")
    [[ "$volume" =~ ^[a-zA-Z0-9][a-zA-Z0-9_.-]+$ ]] || fail 'No named /data volume. Use --backup.'
    [[ $(docker volume inspect --format '{{.Driver}}' "$volume") == local ]] || fail 'Use --backup with an external volume driver.'
    args+=(--mount "type=volume,source=$volume,destination=/source,readonly,volume-nocopy")
fi
# Build from tracked files at exactly this commit. No backup, live volume,
# working tree changes, .env, Git metadata or Compose environment in the image.
image=$(git -C "$root" archive "$revision" -- Dockerfile.staging ':(top,glob)*.py' VERSION translations.json \
    requirements.txt requirements-postgres.txt requirements-cache.txt migrations templates static \
    scripts/{staging_restore,rehearse_restore,sqlite_migration_preflight,sqlite_to_postgres,benchmark_database}.py |
    docker build --quiet -f Dockerfile.staging -)
[[ "$image" =~ ^(sha256:)?[a-f0-9]{12,64}$ ]] || fail 'Unexpected image ID.'
if [[ "$1" == --backup ]]; then
    docker run "${args[@]}" -i "$image" backup "$revision" < "$2"
else
    docker run "${args[@]}" "$image" volume "$revision"
fi

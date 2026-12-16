#!/usr/bin/env bash
# Place the backup outside the checkout. Publish only verified, complete dumps.
set -euo pipefail
umask 077
[[ $# == 1 && -d "$1" ]] || { echo 'Usage: bash scripts/backup-postgres.sh BACKUP_DIRECTORY' >&2; exit 1; }
directory=$(cd -- "$1" && pwd -P)
# The manual and signed-updater paths require the same private destination.
/usr/bin/python3 - "$1" "$directory" <<'PY'
import os, stat, sys
from pathlib import Path
original=Path(os.path.abspath(sys.argv[1]))
p=Path(sys.argv[2])
if original != p:
    raise SystemExit("Unsafe backup directory alias")
info=p.lstat()
if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
    raise SystemExit("Backup directory must be private")
for parent in p.parents:
    info=parent.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid not in (0,os.geteuid())
            or (info.st_mode & 0o022 and not (info.st_uid==0 and info.st_mode & stat.S_ISVTX))):
        raise SystemExit("Unsafe backup directory ancestor")
PY
cd -- "$(dirname -- "$(realpath "$0")")/.."
# Host backups/rehearsals must not silently target another Docker daemon.
if [[ -n "${DOCKER_HOST:-}" || ( -n "${DOCKER_CONTEXT:-}" && "$DOCKER_CONTEXT" != default ) || "$(docker context show 2>/dev/null)" != default ]]; then
    echo 'Nonlocal Docker context refused' >&2
    exit 1
fi
tmp=$(mktemp "$directory/.guildwatch-XXXXXXXX")
trap 'rm -f -- "$tmp"' EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
compose=(docker compose --profile discord)
"${compose[@]}" exec -T postgres pg_dump -U guildwatch -d guildwatch --format=custom > "$tmp"
[[ -s "$tmp" ]] || { echo 'Empty PostgreSQL backup' >&2; exit 1; }
"${compose[@]}" exec -T postgres pg_restore --exit-on-error --file=/dev/null < "$tmp"
archive="$directory/guildwatch-$(date -u +%Y%m%dT%H%M%SZ)-${tmp##*-}.dump"
# Ensure the complete file reaches disk before publishing its directory entry.
/usr/bin/python3 - "$tmp" <<'PY'
import os,sys
fd=os.open(sys.argv[1],os.O_RDONLY|os.O_NOFOLLOW)
try: os.fsync(fd)
finally: os.close(fd)
PY
ln -- "$tmp" "$archive"
rm -- "$tmp"
/usr/bin/python3 - "$directory" <<'PY'
import os,sys
fd=os.open(sys.argv[1],os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
try: os.fsync(fd)
finally: os.close(fd)
PY
printf '%s\n' "$archive"

#!/usr/bin/env bash
# Place the backup outside the checkout. Publish only verified, complete dumps.
set -euo pipefail
umask 077
[[ $# == 1 && -d "$1" ]] || { echo 'Usage: bash scripts/backup-postgres.sh BACKUP_DIRECTORY' >&2; exit 1; }
directory=$(cd -- "$1" && pwd -P)
cd -- "$(dirname -- "$(realpath "$0")")/.."
tmp=$(mktemp "$directory/.guildwatch-XXXXXXXX")
trap 'rm -f -- "$tmp"' EXIT
compose=(docker compose --profile discord)
"${compose[@]}" exec -T postgres pg_dump -U guildwatch -d guildwatch --format=custom > "$tmp"
[[ -s "$tmp" ]] || { echo 'Empty PostgreSQL backup' >&2; exit 1; }
"${compose[@]}" exec -T postgres pg_restore --exit-on-error --file=/dev/null < "$tmp"
archive="$directory/guildwatch-$(date -u +%Y%m%dT%H%M%SZ)-${tmp##*-}.dump"
ln -- "$tmp" "$archive"
printf '%s\n' "$archive"

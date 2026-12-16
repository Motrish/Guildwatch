#!/usr/bin/env bash
# Run from the production checkout on the Docker host. Never expose Docker to the web container.
set -Eeuo pipefail
umask 077
cd -- "$(dirname -- "$(realpath "$0")")/.."
if [[ -n "${GUILDWATCH_UPDATE_STATE_DIR:-}" && -n "${GUILDSYNC_UPDATE_STATE_DIR:-}" && "$GUILDWATCH_UPDATE_STATE_DIR" != "$GUILDSYNC_UPDATE_STATE_DIR" ]]; then
  echo "Conflicting updater state variables; using GUILDWATCH_UPDATE_STATE_DIR" >&2
fi
state="${GUILDWATCH_UPDATE_STATE_DIR:-${GUILDSYNC_UPDATE_STATE_DIR:-/var/lib/guildsync-auto-update}}"
# Refuse unsafe existing state before opening the lock or trusting a key.
/usr/bin/python3 - "$state" <<'PY'
import os, stat, sys
from pathlib import Path
p=Path(sys.argv[1])
if not p.is_absolute() or p.resolve()!=p:
    raise SystemExit("Unsafe updater state path")
for parent in p.parents:
    info=parent.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid not in (0,os.geteuid())
            or (info.st_mode & 0o022 and not (info.st_uid==0 and info.st_mode & stat.S_ISVTX))):
        raise SystemExit("Unsafe updater state ancestor")
p.mkdir(mode=0o700,exist_ok=True)
for path in (p,p/"backups"):
    path.mkdir(mode=0o700,exist_ok=True)
    info=path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid!=os.geteuid() or info.st_mode&0o077:
        raise SystemExit("Unsafe updater state directory")
for name in ("lock","failed","update-public.pem"):
    try:
        info=(p/name).lstat()
    except FileNotFoundError:
        continue
    if (not stat.S_ISREG(info.st_mode) or info.st_uid!=os.geteuid() or info.st_nlink!=1
            or info.st_mode&0o022 or (name!="update-public.pem" and info.st_mode&0o077)):
        raise SystemExit("Unsafe updater state file")
PY
exec 9>>"$state/lock"
flock -n 9 || exit 0
log(){ printf '%s %s\n' "$(date -Is)" "$*"; }
die(){ log "$*"; exit 1; }
[[ "$(git branch --show-current)" == main ]] || die "Expected main branch."
[[ -z "$(git status --porcelain --untracked-files=no)" ]] || die "Tracked local changes; deployment skipped."
case "$(git remote get-url origin)" in
  https://github.com/Motrish/Guildwatch|https://github.com/Motrish/Guildwatch.git|git@github.com:Motrish/Guildwatch.git|https://github.com/Motrish/Guildsync_Server|https://github.com/Motrish/Guildsync_Server.git|git@github.com:Motrish/Guildsync_Server.git|https://github.com/Motrish/Guildwatch_Server|https://github.com/Motrish/Guildwatch_Server.git|git@github.com:Motrish/Guildwatch_Server.git) ;;
  *) die "Unexpected origin remote." ;;
esac
old=$(git rev-parse HEAD)
git fetch --no-tags origin refs/heads/main:refs/remotes/origin/main
candidate=$(git rev-parse refs/remotes/origin/main)
[[ "$old" != "$candidate" ]] || exit 0
git merge-base --is-ancestor "$old" "$candidate" || die "Non-fast-forward update; manual review required."
if [[ -f "$state/failed" && "$(cat "$state/failed")" == "$candidate" ]]; then
  log "Previously failed commit $candidate; waiting for a new commit or manual reset."
  exit 0
fi
# GitHub is public; no token, no incoming webhook. Fail closed on missing CI, rate limiting, or errors.
if ! python3 - "$candidate" <<'PY'
import json, sys, urllib.request, urllib.parse
sha=sys.argv[1]
params=urllib.parse.urlencode(dict(branch="main",event="push",head_sha=sha,per_page=10))
url="https://api.github.com/repos/Motrish/Guildwatch/actions/workflows/ci.yml/runs?"+params
req=urllib.request.Request(url,headers={"User-Agent":"Guildwatch-Host-Updater","Accept":"application/vnd.github+json"})
try:
    with urllib.request.urlopen(req,timeout=15) as response:
        runs=json.load(response)["workflow_runs"]
    # The latest matching push run must be completed and successful.
    runs=[r for r in runs if r["head_sha"]==sha and r["head_branch"]=="main" and r["event"]=="push"]
    latest=max(runs,key=lambda r:r["id"]) if runs else {}
    sys.exit(0 if latest.get("status")=="completed" and latest.get("conclusion")=="success" else 1)
except Exception as exc:
    print("CI check unavailable:",exc,file=sys.stderr)
    sys.exit(1)
PY
then
  log "Commit $candidate has no confirmed successful CI; skipping."
  exit 0
fi
# The public key is provisioned out of band and never updated from the checkout.
[[ "$candidate" =~ ^[0-9a-f]{40}$ ]] || die "Invalid candidate commit."
key="$state/update-public.pem"
[[ -f "$key" && ! -L "$key" ]] || die "Trusted update public key missing; refusing unsigned update."
signature_dir=$(mktemp -d "$state/verify-XXXXXXXX")
trap 'rm -rf -- "$signature_dir"' EXIT
printf 'Guildwatch_Server\n%s\n' "$candidate" > "$signature_dir/manifest"
if ! curl --fail --silent --show-error --location --proto '=https' --proto-redir '=https' --max-time 20 --max-filesize 16384 \
  "https://github.com/Motrish/Guildwatch/releases/download/approved-$candidate/server.sig" -o "$signature_dir/server.sig"; then
  log "No signed approval for $candidate; skipping."
  exit 0
fi
if ! openssl dgst -sha256 -verify "$key" -signature "$signature_dir/server.sig" "$signature_dir/manifest" >/dev/null; then
  die "Invalid release approval signature."
fi
# Host backups/rehearsals must not silently target another Docker daemon.
if [[ -n "${DOCKER_HOST:-}" || ( -n "${DOCKER_CONTEXT:-}" && "$DOCKER_CONTEXT" != default ) || "$(docker context show 2>/dev/null)" != default ]]; then
    echo 'Nonlocal Docker context refused' >&2
    exit 1
fi
compose=(docker compose --profile discord)
services=(guildwatch worker)
[[ -n "$("${compose[@]}" ps --status running -q guildwatch)" ]] || die "Web service not running; initial deployment must be manual."
if [[ -n "$("${compose[@]}" ps --status running -q discord-bot)" ]]; then services+=(discord-bot); fi

# Save exact previous container images before a build can overwrite their tags.
declare -a old_images=() old_tags=()
for service in "${services[@]}"; do
  cid=$("${compose[@]}" ps --status running -q "$service")
  [[ -n "$cid" ]] || die "Missing container: $service"
  iid=$(docker inspect --format '{{.Image}}' "$cid")
  tag=$(docker inspect --format '{{.Config.Image}}' "$cid")
  docker image tag "$iid" "guildsync-rollback-$service:previous"
  old_images+=("$iid"); old_tags+=("$tag")
done

backup_final=$(bash scripts/backup-postgres.sh "$state/backups") || die "PostgreSQL backup failed; update cancelled."
log "Database backup: $backup_final"

healthy(){
  local attempt service cid
  for attempt in $(seq 1 30); do
    if "${compose[@]}" exec -T guildwatch python -c 'import json,urllib.request; assert json.load(urllib.request.urlopen("http://127.0.0.1:8080/health",timeout=3))["status"]=="ok"' >/dev/null 2>&1; then
      local ok=1
      for service in "${services[@]}"; do
        cid=$("${compose[@]}" ps --status running -q "$service")
        if [[ -z "$cid" ]]; then ok=0; break; fi
      done
      if [[ "$ok" == 1 ]]; then return 0; fi
    fi
    sleep 3
  done
  return 1
}
rollback(){
  log "Deployment failed; restoring previous checkout and container images."
  printf '%s\n' "$candidate" > "$state/failed"
  # Do not silently restore the database: that would discard writes made during deployment.
  # A destructive future migration needs manual recovery from the backup.
  if ! git reset --keep "$old"; then log "Checkout rollback failed; manual intervention required."; return 1; fi
  local i
  for i in "${!old_images[@]}"; do
    docker image tag "${old_images[i]}" "${old_tags[i]}" || return 1
  done
  "${compose[@]}" up -d --no-build --no-deps --force-recreate "${services[@]}" || return 1
  healthy || { log "Rollback health check failed. Backup: $backup_final"; return 1; }
  log "Previous version restored; database backup retained."
}
log "Deploying $candidate after successful CI."
if ! git -c core.hooksPath=/dev/null -c merge.autoStash=false merge --ff-only "$candidate"; then die "Fast-forward failed."; fi
if "${compose[@]}" build "${services[@]}" && "${compose[@]}" up -d --no-build --no-deps --force-recreate "${services[@]}" && healthy; then
  rm -f "$state/failed"
  # Retain recent consistent backups; never touch .env or Docker volumes.
  find "$state/backups" -regextype posix-extended -maxdepth 1 -type f -links 1 -uid "$EUID" -perm 0600 -regex '.*/guildwatch-[0-9]{8}T[0-9]{6}Z-[A-Za-z0-9]{8}\.dump' -mtime +14 -delete
  log "Deployment successful: $candidate"
else
  rollback || true
  exit 1
fi

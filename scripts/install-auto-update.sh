#!/usr/bin/env bash
set -euo pipefail
[[ $EUID -eq 0 ]] || { echo "Run as root on the Docker host."; exit 1; }
repo=$(cd -- "$(dirname -- "$(realpath "$0")")/.." && pwd -P)
[[ "$repo" =~ ^/[A-Za-z0-9._/-]+$ ]] || { echo "Use a repository path without spaces or special characters."; exit 1; }
for cmd in git docker python3 flock systemctl curl openssl; do command -v "$cmd" >/dev/null || { echo "Missing command: $cmd"; exit 1; }; done
cd "$repo"
[[ "$(git branch --show-current)" == main ]] || { echo "Checkout main first."; exit 1; }
[[ "$(stat -c %u "$repo")" == 0 && "$(stat -c %u "$repo/.git")" == 0 ]] || { echo "Use a root-owned production checkout."; exit 1; }
[[ -z "$(git status --porcelain --untracked-files=no)" ]] || { echo "Commit or resolve tracked local changes first."; exit 1; }
docker compose version >/dev/null
[[ -n "$(docker compose ps --status running -q guildwatch)" ]] || { echo "Deploy and start Guildwatch manually first."; exit 1; }
install -d -m 0700 /var/lib/guildsync-auto-update/backups
cat > /etc/systemd/system/guildsync-auto-update.service <<EOF
[Unit]
Description=Guildsync CI-gated automatic deployment
After=docker.service network-online.target
Wants=network-online.target
Requires=docker.service

[Service]
Type=oneshot
WorkingDirectory=$repo
ExecStart=/bin/bash $repo/scripts/auto-update.sh
UMask=0077
TimeoutStartSec=0
EOF
cat > /etc/systemd/system/guildsync-auto-update.timer <<'EOF'
[Unit]
Description=Check Guildsync main for tested changes

[Timer]
OnBootSec=90s
OnUnitInactiveSec=2min
AccuracySec=15s
Unit=guildsync-auto-update.service

[Install]
WantedBy=timers.target
EOF
[[ -f /var/lib/guildsync-auto-update/update-public.pem ]] || { echo "Install the independently provisioned public key before enabling the timer."; exit 1; }
systemctl daemon-reload
systemctl enable --now guildsync-auto-update.timer
echo "Auto-update enabled. Logs: journalctl -u guildsync-auto-update.service -f"

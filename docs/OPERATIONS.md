# Operations and updates

## Diagnostics

Use /health for database readability and Control Center system diagnostics for local worker and integration observations. Check service status and sanitized logs:

    docker compose ps
    docker compose logs --tail=100 guildwatch worker postgres
    docker compose logs --tail=100 discord-bot

Check HTTPS origin, exact OAuth callback, proxy forwarding, allowed hosts and API credentials for failed login. Never post raw OAuth callback URLs, tokens, private ICS URLs or database files. A healthy web process does not prove Discord or Blizzard connectivity. See [Docker image revision evidence](IMAGE_PROVENANCE.md) for a read-only image identity check; metadata does not authorize an update or activation.

## Transition from the retired backup integration

Guildwatch no longer creates database dumps, schedules backups, restores archives,
uploads to restic or sends backup notifications. PostgreSQL data, assets and
database secrets remain in their existing named volumes. A new installation
needs only the base Compose configuration. Loss of those volumes can cause
permanent loss of application-specific data, including raid signups and settings.

For an existing installation with the optional legacy integration, plan a
separate operator-approved maintenance window before deploying this revision:

1. Stop the signed updater timer and wait until any running deployment completes.
2. Disable the installed legacy timers and wait for any active oneshot
   services to finish. Check their status first; omit units that were never installed.
   The exact retired unit stems are `guildwatch-backup`,
   `guildwatch-backup-monitor`, `guildwatch-recovery`,
   `guildwatch-recovery-monitor`, `guildwatch-offsite`,
   `guildwatch-backup-alerts`, `guildwatch-dr` and `guildwatch-dr-monitor`.
   Use `systemctl disable --now UNIT.timer` for each installed timer; verify
   none remain scheduled. Do not start the retired services.
3. Remove only the `deploy/compose.backup-status.yaml` entry from the
   existing COMPOSE_FILE setting (in the environment or .env, preserving
   all other files and the configured separator); also remove any equivalent
   explicit -f argument. The retired override no longer exists in the checkout.
   Remove the unused GUILDWATCH_BACKUP_STATUS_DIRECTORY setting if present.
4. Manually deploy the reviewed, CI-green and independently signed revision
   while the old updater is stopped (the old updater would still create a dump). Keep
   the same Compose project name, custom overrides and persistent volumes.
   Verify the web container no longer has the legacy status mount and
   /health, worker and account/raid data remain available.
5. The old host files under /usr/local/lib/guildwatch-backup and the disabled
   systemd unit definitions are inert after retirement; do not invoke them.
   Leave existing archives, private configuration, credentials, status files,
   remote repositories and production data untouched. Do not run restic prune,
   archive deletion, or `docker compose down -v`. Re-enable only the signed
   updater if independently authorized.

## Signed updates

The legacy host updater must require successful main push CI and detached RSA approval for the exact commit. The private key belongs only on an independent trusted signing workstation. Verify the public key fingerprint out of band. The updater and signer use Motrish/Guildwatch. Follow [repository migration](REPOSITORY_MIGRATION.md) and [service migration](SERVICE_MIGRATION.md); live signed-update acceptance (#47) remains mandatory. Do not bypass these gates. See README signed automatic updates. Keep the same Compose project and volume. A failed deployment can restore previous code/images but cannot automatically undo schema changes or database writes.

## Acceptance

Test persistent installation/upgrade, unsigned update refusal, wrong signature, failed health, rollback and supported upgrade paths on a disposable instance. Record commit, environment and sanitized evidence in #47/#107. No live test is claimed by this document.

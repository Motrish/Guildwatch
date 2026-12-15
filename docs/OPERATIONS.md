# Operations, updates and recovery

## Diagnostics

Use /health for database readability and Control Center system diagnostics for local worker and integration observations. Check service status and sanitized logs:

    docker compose ps
    docker compose logs --tail=100 guildwatch worker postgres
    docker compose logs --tail=100 discord-bot

Check HTTPS origin, exact OAuth callback, proxy forwarding, allowed hosts and API credentials for failed login. Never post raw OAuth callback URLs, tokens, private ICS URLs or database files. A healthy web process does not prove Discord or Blizzard connectivity.

## Backup

From the checkout, use a private directory outside the repository. The helper uses pg_dump in custom format and reads the archive through pg_restore before publishing the file with mode 0600. It exits on failure. Check restoration separately.

    umask 077
    install -d -m 0700 /var/backups/guildwatch
    archive=$(bash scripts/backup-postgres.sh /var/backups/guildwatch) || exit 1
    printf '%s\n' "$archive"

Keep encrypted off-host copies. Protect .env, Compose settings, proxy configuration and the updater verification key separately. Dumps contain user data and secrets. Schedule regular backups in addition to pre-update backups.

## Recovery rehearsal

Use an isolated host, a new project name, the original application version and a trusted archive. Block outbound integrations before starting application processes. Set `archive` to the absolute path of the copied dump. Start only PostgreSQL so the destination database remains empty. Never point these commands at an existing installation.

    export COMPOSE_PROJECT_NAME=gw-restore-test
    export GUILDWATCH_BIND_ADDRESS=127.0.0.1
    docker compose up -d --wait postgres
    docker compose exec -T postgres pg_restore --single-transaction --exit-on-error -U guildwatch -d guildwatch < "$archive" || exit 1
    docker compose up -d --build
    docker compose ps
    curl -fsS http://127.0.0.1:8080/health

Verify account, guild, calendar and signup counts, permissions and privacy obligations. Measure recovery time and backup age for #48. A production recovery requires a separate decision about newer writes. Preserve the current database, stop writers and disable automatic updates before any approved cutover.

## Signed updates

The legacy host updater must require successful main push CI and detached RSA approval for the exact commit. The private key belongs only on an independent trusted signing workstation. Verify the public key fingerprint out of band. The updater and signer use Motrish/Guildwatch. Follow [repository migration](REPOSITORY_MIGRATION.md) and [service migration](SERVICE_MIGRATION.md); live signed-update acceptance (#47) remains mandatory. Do not bypass these gates. See README signed automatic updates. Keep the same Compose project and volume. A failed deployment can restore previous code/images but cannot automatically undo schema changes or database writes.

## Acceptance

Test backup/restore, unsigned update refusal, wrong signature, failed health, rollback and supported upgrade paths on a disposable instance. Record commit, environment and sanitized evidence in #47/#48/#107. No live test is claimed by this document.

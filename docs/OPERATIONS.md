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

## Recovery measurement and target-host acceptance (#48, #176)

CI restores a custom-format archive to a separate empty database in its disposable Compose project. It checks every public table's row count and canonical JSON row digest against the source with fixture writers stopped. It reports backup duration, restore-and-verification duration, archive size, table count and age since backup start, without printing table contents or digests. These are isolated database recovery measurements, not end-to-end RTO or a proven RPO for a live deployment.

For operator acceptance use a separate host/project, a reviewed commit, a representative protected backup and blocked outbound integrations. Do not run restore commands against the live database. Record UTC backup start, last known committed transaction, restore start, database verification complete, application health and login/role/calendar checks complete. RTO is elapsed time from recovery start until the service is verified usable; observed data-loss window is measured from the recovered last committed data to the simulated incident, not merely from the archive modification time. Include off-host retrieval and any configuration/asset restore in the end-to-end rehearsal. Keep detailed counts and secrets private; share only sanitized outcomes, elapsed times, commit and host sizing. Agree maximum tolerable RPO/RTO with the operator before closing #48/#176. The existing read-only live QA tool can collect bounded target HTTP samples; opt-in guild pages may refresh application caches and require operator approval. Do not infer concurrent production performance from these samples.


### Network-isolated database rehearsal

On a trusted, preferably separate Linux recovery host with Docker, Python 3, GNU coreutils, sufficient free storage and a reviewed local `postgres:17` image, run:

    bash scripts/rehearse-postgres-restore.sh /private/path/to/trusted-backup.dump

The helper creates a new PostgreSQL container with no network, published ports, bind mounts or deployment volumes, restores as a newly created non-superuser application role, verifies schema metadata and readable tables, then removes only its own container and anonymous volume. It does not start the web app, worker or bot. It does not pull images or use deployment credentials. Invalid archives fail; only a stage and aggregate timing/size/table metrics are printed. A forced interruption can leave a disposable container: inspect its label `org.guildwatch.recovery=disposable` and remove only the identified rehearsal container and its own anonymous volume. Do not run generic Docker volume cleanup. Use only a trusted archive, and verify adequate storage and CPU headroom. The backup remains unchanged.

This is a database-only test, not full #48/#176 acceptance. Compare source/restored data from a consistent backup-time reference where available, restore protected configuration/assets on a separate blocked-egress host, and verify application login, calendar, permissions and worker state before measuring end-to-end RTO. Record the last recovered committed data and simulated incident time for RPO. Do not share the archive, credentials, cookie values, raw logs or table contents.

### Current host acceptance sequence

1. Confirm the reviewed deployed main SHA and all five successful CI jobs. Check Compose service states and web health. The optional Discord bot must be healthy when configured, or intentionally not enabled; web health alone does not establish bot readiness. Check the first startup failure locally (missing token or public HTTPS origin, invalid token, gateway intents, connection/database failure); share only the exception class and redacted reason. Never print the token or a full environment dump.
2. Open a fresh authenticated browser session for the actual HTTPS origin. Run the existing Live QA with the correct account role, `--guild-pages --samples 5 --compose-check`. A 403 at the dashboard probe is a failed session check, not a result for the later guild pages; renew the session or investigate server-side authorization before retrying. Check recipes, raid series, member/admin denial and all selected route timings. Review report for FAIL/SKIP/MANUAL rather than treating an exit code as release approval.
3. Create a protected backup and transfer it securely to a recovery host. Run the database-only helper above, then complete application-level recovery and protected configuration verification on an isolated host. Agree RPO/RTO and document observed measurements. A separate signed update/rollback rehearsal remains mandatory under #47/#107.
4. Record the deployed SHA, host sizing, redacted results and remaining exceptions in #48/#176/#86. Keep those issues open until their required real-host evidence and operator decisions exist.

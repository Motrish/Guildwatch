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

## Scheduled PostgreSQL backups (systemd)

### Automatic installation (recommended)

On the Docker host, after the reviewed and approved application version including the backup-history, recovery and external status readers is deployed, run as root from its trusted checkout:

    cd /docker/Guildwatch
    docker compose ls
    python3 scripts/install-postgres-backup.py --project guildwatch --apply

Replace the example project name with the actual existing Compose project. The explicit --apply authorizes installing/updating the host script, units and configuration, taking an initial verified backup and isolated restore rehearsal if needed, and recreating **only** the web container with the already-running image if the status mount is absent. It never pulls, builds, fetches or signs an image, deploys another revision, stops/recreates the deployment database, deletes deployment volumes or restores data into the deployment. The isolated rehearsal creates and removes only its disposable container and anonymous volume. Use the normal approved deployment process first if the running image lacks history or recovery support. Existing scheduled archive retention still applies on a newly required successful backup.

The installer requires a local default Docker context, root-owned non-writable checkout/ancestors and canonical absolute paths without spaces or shell metacharacters, /usr/bin/python3 3.11+, systemd and working Compose. It validates the existing live web configuration hash and image identity, exact project/working directory and healthy PostgreSQL, then compares the actual before/after Compose models allowing only the dedicated web-only read-only mount. Shell-only overrides, remote Docker contexts, changed running configuration, unsupported multiline/duplicate dotenv syntax, customized systemd units/drop-ins and conflicting existing backup settings fail closed. Resolve the cause locally; do not bypass the checks. Existing .env contents/comments are preserved except the managed Compose file list and appended settings; the file is private (0600). Existing unit definitions that differ from the shipped version require separate operator review. The managed host wrapper is updated atomically.

The installer takes both its own exclusive lock and the existing signed updater's lock. Use --updater-state-directory with the actual updater state directory if customized (default /var/lib/guildsync-auto-update); do not run manual deployments simultaneously. Optional --backup-directory and --status-directory must match any existing backup.env configuration, be distinct dedicated directories outside the checkout and updater state, and not overlap other installation paths. An existing archive collection without scheduled status or unexpected files in the status directory requires operator review; it is not automatically adopted. It creates private directories with mode 0700, the dedicated sanitized export directory with 0755, and checks existing permissions rather than recursively changing ownership. The default private/public paths are the same as the manual procedure below.

On success the JSON summary identifies whether host files, Compose environment, initial backup, initial recovery or web recreation were necessary. Healthy reruns skip a new dump, recovery and web recreation, but revalidate the configuration, reload systemd, ensure all six timers are enabled/active, refresh the monitors, and verify status inside the unprivileged web container. A persistent timer may independently run a due backup. No additional web access to Docker or host archives is granted.

On failure the exit code is nonzero and the stage/reason is redacted. If a changed Compose environment leads to a failed web recreation, the installer restores the prior .env and attempts to recreate the prior web configuration using the same local image. Review service health; rollback is best-effort, not a transaction across systemd and Docker. Previously created backups and host files are retained. A crash or failed timer/monitor verification can leave a partial installation; inspect systemd and Compose locally before retrying. In particular, if the active web configuration hash differs from the checkout after an interrupted recreation, resolve it with the approved deployment procedure. Offsite transfer and ntfy are optional host-only services; without the separate private configuration files they remain disabled. A failed external monitor does not prevent local installation; inspect external_monitor_healthy and the diagnostics panel.

Verify after installation:

    systemctl list-timers --all 'guildwatch-backup*' 'guildwatch-recovery*'
    journalctl -u guildwatch-backup.service -u guildwatch-backup-monitor.service -u guildwatch-recovery.service -u guildwatch-recovery-monitor.service -n 50 --no-pager
    docker compose ps

Open platform administration → system diagnostics to verify the current backup, isolated recovery and their histories. Actual target-host installation and recovery acceptance remain required.

### Manual installation

Run the backup on the Docker host, not inside the application container. The host needs Python 3.11+, systemd, Bash, GNU coreutils and working Docker Compose. Use the actual deployment project name (confirm with `docker compose ls`) and a trusted root-controlled checkout. The timer deliberately uses a separate directory for scheduled backups; never point it at the signed updater's pre-update backups or an unrelated archive collection.

As root, from the reviewed Guildwatch checkout:

    install -d -m 0700 /var/backups/guildwatch/scheduled /etc/guildwatch
    install -d -m 0755 /usr/local/lib/guildwatch-backup
    install -o root -g root -m 0755 scripts/scheduled-postgres-backup.py /usr/local/lib/guildwatch-backup/
    install -o root -g root -m 0644 deploy/systemd/guildwatch-backup{,-monitor}.{service,timer} /etc/systemd/system/

Create `/etc/guildwatch/backup.env` as root with mode 0600. Example for a deployment at /docker/Guildwatch with Compose project guildwatch:

    GUILDWATCH_BACKUP_CHECKOUT=/docker/Guildwatch
    GUILDWATCH_BACKUP_DIRECTORY=/var/backups/guildwatch/scheduled
    COMPOSE_PROJECT_NAME=guildwatch

Use absolute, canonical paths (no symlink aliases). The backup directory must already exist, be owned by the service user, have no group/other access and be outside the checkout. The config must contain no database credentials; the existing Compose helper uses the database container's local access. Verify the deployment project and paths before enabling the timer. Root has Docker privileges; neither unit grants them to the application. Do not let an untrusted user modify the checkout or service files.

    chmod 600 /etc/guildwatch/backup.env
    systemctl daemon-reload
    systemctl start guildwatch-backup.service
    systemctl start guildwatch-backup-monitor.service
    systemctl enable --now guildwatch-backup.timer guildwatch-backup-monitor.timer
    systemctl list-timers --all 'guildwatch-backup*'

Backups run at 00:00, 06:00, 12:00 and 18:00 UTC. Persistent timers catch up after host downtime (one missed invocation, not every missed backup). A manual first backup is mandatory. The scheduler calls the existing custom-format pg_dump/pg_restore validation helper; it hashes and synchronizes the resulting private archive, atomically records successful backup metadata, and only then removes matching regular, private scheduled archives older than exactly 30 days by modification time. It never follows symlinks, traverses subdirectories or deletes the latest archive or hardlinked files. A process lock rejects overlapping scheduled runs. Failed backups preserve previous valid backups and skip retention. A failed cleanup is also reported as a failure. Interrupted temporary files may need a separate operator review; they are not automatically deleted by retention.

The independent monitor runs every 15 minutes. It fails on missing/failed/overdue attempts, a missing or altered latest archive, invalid metadata or permissions, and a backup older than seven hours from its start. The seven-hour alert threshold allows one hour of operational grace; the scheduled interval is six hours, not a proven six-hour RPO. A check reads the latest archive to verify its SHA-256, so account for I/O on large installations. Neither the status file nor the checksum protects against a privileged attacker who can rewrite both. Copy archives and protected configuration to encrypted off-host storage under a separate retention policy. Local backups alone do not protect against host loss.

    systemctl status guildwatch-backup.service guildwatch-backup-monitor.service
    journalctl -u guildwatch-backup.service -u guildwatch-backup-monitor.service -n 50 --no-pager
    python3 /usr/local/lib/guildwatch-backup/scheduled-postgres-backup.py check --directory /var/backups/guildwatch/scheduled

The check emits a small JSON result and exits nonzero on failure, suitable for an existing external monitoring agent. The units enter a failed state on error and write redacted output to the journal. Configure external alert delivery or an operator-specific systemd OnFailure hook independently; there is no built-in mail, Discord or Prometheus endpoint and no automatic external notification. Independent host-outage monitoring is optional and not required for this installation (#48); a stopped host or disabled timer cannot reliably report its own outage.

Keep the private status file with the scheduled archives. If it is invalid, the wrapper fails closed rather than pruning any files. Investigate locally before moving it aside and running a new backup. Never share raw archives or the private metadata file. Review the systemd units and reinstall the script and unit files from a trusted updated checkout when changing backup automation; reload systemd afterwards. To disable scheduling without deleting any backups:

    systemctl disable --now guildwatch-backup.timer guildwatch-backup-monitor.timer

The signed updater's separate pre-update backups retain their existing policy and are not pruned by these timers. Database-only backups do not include .env, asset volumes, proxy configuration or the verification key. Test complete recovery and off-host retrieval before accepting RPO/RTO (#48/#176).

### Optional backup status in system diagnostics

The host monitor can publish only a bounded, allowlisted JSON observation in a dedicated directory. The web service reads it using a read-only bind mount; it has no backup archive access, Docker socket, systemd access, host credentials or write privilege. No new HTTP route or permission is introduced. Platform administrators see the card on the existing system diagnostics page. With no export configured, the card explicitly says so.

After reviewing and deploying the corresponding commit, create a **dedicated empty** root-owned directory outside the backup directory and checkout (do not reuse a directory containing anything else):

    install -d -o root -g root -m 0755 /var/lib/guildwatch-backup-status

Add this line to the existing root-only /etc/guildwatch/backup.env (do not overwrite existing settings):

    GUILDWATCH_BACKUP_STATUS_DIRECTORY=/var/lib/guildwatch-backup-status

Reinstall the reviewed scheduled-postgres-backup.py into /usr/local/lib/guildwatch-backup/ using the installation instructions above. Run the monitor service once. Check its journal and the sanitized status file (mode 0644; archive names, paths, hashes and secrets are never exported).

Enable the optional Compose override consistently for deployment, the updater and manual Compose operations. If no other COMPOSE_FILE configuration is used, add the following to the checkout's existing .env without overwriting other settings:

    COMPOSE_FILE=compose.yaml:deploy/compose.backup-status.yaml

If COMPOSE_FILE is already customized, append the override to the existing list using the host's Compose path separator; do not replace existing settings. Keep the same Compose project name and existing volumes. For a non-default host directory, also set GUILDWATCH_BACKUP_STATUS_DIRECTORY in the Compose environment to exactly the same absolute path. The optional bind mount is web-only and refuses to create a missing source directory. Verify the resulting configuration locally (it may contain secrets; do not share raw output). Recreate the web service through the normal approved deployment procedure to apply the mount. Do not mount the private archive directory, the private status file or any other host directory.

The card displays the latest successful backup timestamp and size, last monitor observation, attempt state, and integrity outcome. The next displayed time is the next regular six-hour UTC boundary only when the host reports that guildwatch-backup.timer is active; a persistent catch-up or manual invocation may occur earlier. A stale observation (older than 20 minutes) or malformed/missing status cannot show current verified integrity. On backup failure the previous successful timestamp and size remain historical, while integrity is unknown unless currently verified. A SHA-256 observation is not a recovery test. The status bridge is optional and is not an external alarm delivery mechanism. Disable the override to remove the mount; the private backups and timers remain unaffected.

### Backup history (rolling 30 days)

The scheduled backup wrapper now atomically records admitted attempts together with its private status. Each completed record contains only start/end UTC epoch times, elapsed monotonic milliseconds (including verification and retention), verified archive size in bytes if available, outcome and a fixed failure-stage code. A failed retention step may still have produced a verified archive; it is counted as a failed operation, and its archive size is shown. Unknown sizes/durations are displayed as unavailable rather than zero. An interrupted history-aware run is recorded once the next invocation acquires the exclusive lock; duration is unknown. A current unfinished run is represented by the existing current-status card, not counted as a completed attempt. Monitor polls, missed timer invocations, overlapping rejected attempts, preflight failures before the private status can be written and failed metadata writes are not silently counted as successful or reconstructed from files.

The same opt-in, read-only status export includes the history (public schema 2). The new web reader accepts legacy schema 1 with no history, and the host wrapper accepts existing private metadata with no history. No historical success or failure is fabricated for earlier versions. Deploy the new web image before installing the updated host wrapper; the previous web version does not understand schema 2. Reinstall the reviewed wrapper and run the monitor using the existing steps. Do not copy the private status file into the public directory. No additional Compose mount, host privilege, API route, or database migration is needed. A downgrade to the old host wrapper may reject the larger state file or discard history; preserve private state and archives, and use an explicitly reviewed recovery procedure rather than silently deleting or editing them.

The history is limited to the last 30 x 24 hours by attempt start time and at most 256 records, enough for the normal 120 scheduled runs plus additional invocations. Each new attempt prunes expired history records (not backup archives), and both monitor export and web rendering filter the rolling window independently even when no new run completes. If the record cap is exceeded the recorded coverage start advances and the UI indicates incomplete coverage. Statistics refer to observed attempts only, not scheduled availability or guaranteed RPO. The success rate excludes neither failed nor interrupted recorded attempts; the average duration uses successful attempts only. Failure categories are dump, archive verification, retention cleanup and interruption. Archive sizes are historical, not proof that retained files still exist. Monitor staleness remains explicit. The status reader and writer have bounded JSON sizes and strict field/enum validation; raw errors, checksums, filenames, credentials and database content are not exported. The systemd journal and external alerts remain necessary for failures that cannot be recorded in private state.


### Weekly isolated recovery rehearsal

The installer also installs the recovery wrapper, shared validation module, restore helper and four new systemd units. The recovery timer runs each Sunday at 03:00 UTC, with Persistent=true for one catch-up invocation. The independent recovery monitor runs every 15 minutes. A first successful rehearsal is required on installation unless a current successful rehearsal already exists. The normal six-hour backup cadence and 30-day archive retention remain unchanged. Upgrade the reviewed application image before rerunning the installer; it must support the new read-only recovery reader. Existing backup units and environment values are unchanged.

The rehearsal opens the last verified scheduled archive under the existing backup lock, releases the lock, checks its size and SHA-256, then passes an open descriptor rather than the private directory or archive path to the host helper. Normal retention can unlink an old file without invalidating the open descriptor. No production connection, production volume, bind mount, exposed port, or network is used by the restore container. It uses the local postgres:17 image (no pull), a random bootstrap password and an independent non-superuser application role. It restores in a single transaction and checks the schema marker, session-secret existence, valid indexes and readability of all public tables. The disposable container is restricted to 512 MiB RAM (no extra swap), 0.5 CPU and 128 processes. It can still consume local disk space: ensure capacity for a complete uncompressed restore and anonymous volume. The 30-minute subprocess deadline plus cleanup grace limits runtime; hashing and cleanup also have the systemd 40-minute service timeout. Large databases may require separately reviewed resource and time limits. No production data is printed. The helper uses only a disposable anonymous volume and removes it with its own container. The scheduled runner retains a private random-name marker to clean up only that labeled container on the next admitted run if abruptly interrupted. Review failed cleanup or interrupted service locally; no wildcard deletion is performed. A host crash or unavailable Docker daemon can leave a disposable container/volume until cleanup succeeds.

Recovery metadata is separate from the backup state, stored atomically with mode 0600 under the scheduled backup directory. The status bridge publishes recovery.json alongside status.json, using the existing dedicated read-only web mount, with only timestamps, archive size, elapsed duration, outcome, table count and fixed error codes. No filenames, hashes, secrets, container names or raw error text are exported. The independent monitor signals nonzero on missing, failed, overdue or invalid observations, inactive recovery timer, or a successful rehearsal older than eight days. While a rehearsal is running, its state is distinct from success and the last result remains visible. An interrupted attempt is recorded on the next admitted rehearsal; the rolling 30-day history is capped at 64 entries and incomplete coverage is labeled. A stale public observation (over 20 minutes) is shown as stale. The regular next UTC slot is not a guarantee of actual activation. The scheduled rehearsal rejects archives older than the local backup freshness threshold, measured from backup start, not dump completion. An operator can still manually restore an older valid archive on an isolated recovery host; that does not constitute current recovery evidence.

Manual operations after installation:

    systemctl start guildwatch-recovery.service
    systemctl start guildwatch-recovery-monitor.service
    systemctl list-timers --all 'guildwatch-recovery*'
    journalctl -u guildwatch-recovery.service -u guildwatch-recovery-monitor.service -n 50 --no-pager

To stop future recovery scheduling without touching backups:

    systemctl disable --now guildwatch-recovery.timer guildwatch-recovery-monitor.timer

For manual provisioning, the additional files are scripts/scheduled-postgres-recovery.py, scripts/rehearse-postgres-restore.sh and recovery_status.py, copied into /usr/local/lib/guildwatch-backup/ (root-owned, executable scripts 0755, module 0644), and deploy/systemd/guildwatch-recovery{,-monitor}.{service,timer} into /etc/systemd/system/ (root-owned 0644). Reinstall the updated backup wrapper as well. Reload systemd, run the recovery service, enable both recovery timers, then run the recovery monitor. Use the same backup.env and status export directory. Do not copy private recovery metadata into the public directory.

This is a database-only recovery rehearsal, not proof of application usability, off-host retrieval, source parity, complete instance recovery or an incident RPO/RTO. Optional external notification delivery and encrypted off-host backups are described below; target-host recovery acceptance remains separate.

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


## Optional encrypted offsite backups and ntfy alerts

The reviewed application image must contain external_backup_status.py before rerunning the existing installer. It installs guildwatch-offsite{.service,.timer} and guildwatch-backup-alerts{.service,.timer}, the external host wrapper and shared read-only status reader. The original local backup and recovery schedules, retention and authorization remain unchanged. No package is downloaded by the installer, no remote repository is created automatically, and no credentials are written to the checkout, Docker .env, database, or web container.

### restic over HTTPS

Provision a **dedicated remote rest-server repository on a different physical host/site** with a valid TLS certificate, dedicated restricted credentials and preferably server-enforced append-only access for the backup host. Install a supported, security-patched restic package providing /usr/bin/restic through the host's normal package management. The current supported backend is rest:https://, with separate REST authentication; plain HTTP, local paths, embedded credentials, query strings, and command-based backends are refused. The endpoint must be trusted. The authenticated loopback relay uses the host CA store, forwards only REST repository operations to the configured HTTPS origin, rejects all redirects (including HTTP downgrades), and refuses deletion except transient restic locks. The relay uses a fresh random local credential for each transfer; actual server credentials are sent only to the upstream HTTPS server. Repository paths must consist of nonempty URL-safe segments; a dedicated subpath is required. Uploads of a single REST object are capped at 256 MiB. TLS verification is never disabled. The loopback transport handles already encrypted restic objects, not raw database archives.

Initialize the dedicated repository once, using the normal restic procedure on a trusted administration host with the intended encryption password. Keep the encryption password and disaster-recovery access credentials in a separate secure store; loss of the encryption password makes the backups unusable. The Guildwatch uploader does not run restic init, forget, prune, unlock, repair or restore against deployment data.

As root, create the private configuration **after** the installer has created /etc/guildwatch (0700). Use a root-only editor with no world-readable swap or backup files; never use real secrets on the command line. Create /etc/guildwatch/restic.json with mode 0600, replacing the example values locally:

    {
      "repository": "rest:https://backup.example.net/guildwatch/",
      "username": "REPLACE_WITH_DEDICATED_USERNAME",
      "server_password": "REPLACE_WITH_REST_AUTH_SECRET",
      "password": "REPLACE_WITH_REPOSITORY_ENCRYPTION_SECRET"
    }

All four keys are required. No extra fields or shell evaluation are supported. The credentials are read from this private file and passed only to the host restic child via its explicitly constructed environment. The restic repository password is distinct from the server authentication password. Remove or move the file to another private location to disable offsite transfer (do not delete the repository or state). Existing config and state are never overwritten by the installer.

    systemctl start guildwatch-offsite.service
    systemctl start guildwatch-backup-alerts.service
    systemctl list-timers --all 'guildwatch-offsite*' 'guildwatch-backup-alerts*'

The scheduled offsite transfer runs at 01:00, 07:00, 13:00 and 19:00 UTC, with persistent catch-up. Start it manually after configuration for the initial verification. The local backup lock is held only while opening the latest admitted archive, not for the upload; the descriptor remains usable across an unlink by retention. The archive must be private, match the recorded size and SHA-256, and have a start timestamp within the local seven-hour freshness threshold. restic streams only that archive as guildwatch.dump in a snapshot with fixed host guildwatch and tag guildwatch-postgres. It encrypts the data before storing it remotely. After successful transfer the exact returned snapshot is read back via restic dump with caching disabled, streamed directly through SHA-256 and length verification; no plaintext temporary restore file is written. Each transfer and read-back has a 45-minute deadline and the service has a 100-minute overall limit. This doubles the data transfer for verification; large deployments must plan bandwidth and time accordingly. A failed transfer preserves the last verified snapshot metadata and never deletes the local archive. Missed/failed offsite transfers do not cause the local retention to stop; monitor and resolve failures before the local copies expire.

The independent external monitor runs at minutes 05,20,35,50 UTC, after the existing local monitors. It detects missing, invalid, failed, overdue or stale offsite evidence, and an inactive offsite timer. A verified source older than eight hours is stale; this is an operational threshold, not a proven RPO. Evidence is bound to the exact private configuration (including changed credentials); changing configuration requires a new successful transfer. The freshness threshold uses the original backup start time rather than its completion time. After upgrading from the previous identity scheme, the first offsite transfer must establish new evidence. A prior verification does not prove that the snapshot still exists or that the remote repository is continuously reachable.

### Offsite retention and recovery

Recommended policy: retain 30 daily, 12 weekly and 12 monthly snapshots (plus any protected incident copies). **Apply on the independent backup administration host**, not with the Guildwatch upload credential. For this dedicated repository, with the administrator's securely supplied restic environment, review the dry run first:

    restic forget --host guildwatch --tag guildwatch-postgres --group-by host,paths,tags --keep-daily 30 --keep-weekly 12 --keep-monthly 12 --dry-run

After reviewing the retained snapshots, approving deletion and checking that the repository is healthy, execute the corresponding policy without --dry-run, and perform prune separately with the administrator credential. For an append-only repository, review the official restic append-only retention guidance and use time-window retention/protected copies where appropriate to defend against an attacker adding misleading snapshots. Do not schedule destructive retention on an untrusted upload host. Monitor remote capacity independently. The application cannot enforce remote append-only policy or verify that the destination is physically offsite.

For actual recovery, use a separate trusted host, securely supply the restic repository/password credentials and list snapshots. Choose the exact reviewed snapshot ID, then stream the archive into a new private directory with umask 077:

    restic dump SNAPSHOT_ID /guildwatch.dump > /private/recovery/guildwatch.dump

Verify the retrieved archive using the existing isolated PostgreSQL rehearsal procedure, then separately validate complete application/configuration/asset recovery. Do not restore into production as an automated test. Database dumps do not include assets, Compose/proxy configuration, signing keys or other host files; protect those separately. Read-back verification of one archive is not a full offsite recovery drill.

### ntfy

Provide an HTTPS ntfy endpoint and a dedicated private topic, with an access token restricted to publishing to that topic. Ensure subscribers are authorized; do not use a public topic. Create /etc/guildwatch/ntfy.json with mode 0600:

    {
      "url": "https://notify.example.net/guildwatch-private",
      "token": "REPLACE_WITH_NTFY_ACCESS_TOKEN"
    }

The host monitor publishes fixed generic messages for local backup, isolated recovery and offsite failure, stale or unavailable observations, and a recovery notice after a delivered incident returns to normal. Healthy initial observations do not emit notifications. It deduplicates per component/exact configuration, retries failed deliveries on the next poll while the incident remains actionable and sends a reminder after 24 hours while an incident remains unhealthy. Running attempts are neutral until overdue. A missing ntfy configuration is disabled, not an error. Removing the configuration disables delivery without deleting previous private state. No redirects, inherited proxies, credentials in URLs or raw exception messages are allowed. TLS uses the host trust store. Only HTTP 2xx is treated as accepted, not as proof that a subscriber received or displayed the message. Delivery is at-least-once on a crash between server acceptance and durable acknowledgment; no exactly-once claim is made. A host shutdown or loss of network cannot reliably alert through its own service; independent host/heartbeat monitoring is optional and explicitly waived for this installation (#48). The monitor exits nonzero when configured offsite or notification service is unhealthy, while local backup/recovery remain independent.

### Status and operations

The existing dedicated status directory now contains external.json alongside status.json and recovery.json. The new reader accepts only bounded allowlisted fields: checked/attempt/verified/source timestamps, archive size, duration, fixed status/error codes, last accepted notification and pending count. No repository URL, username, topic, token, password, archive path, hash or snapshot identifier is exported. Only existing platform administrators see these observations; no new API or host execution access is introduced. If the external monitor is stale (over 20 minutes) the panel does not claim current health. The private state files offsite-state.json and backup-alert-state.json live with the scheduled archives and are atomically persisted with mode 0600. Invalid private state fails closed; inspect it locally rather than deleting it or posting it into support chats.

    journalctl -u guildwatch-offsite.service -u guildwatch-backup-alerts.service -n 50 --no-pager
    systemctl list-timers --all 'guildwatch-backup*' 'guildwatch-recovery*' 'guildwatch-offsite*'

To stop scheduling without touching any local or remote data:

    systemctl disable --now guildwatch-offsite.timer guildwatch-backup-alerts.timer

Disabling the alert timer also stops the combined external-status publisher and is displayed as stale. No production service is stopped.

Official references: https://restic.readthedocs.io/en/stable/030_preparing_a_new_repo.html , https://restic.readthedocs.io/en/stable/060_forget.html and https://docs.ntfy.sh/publish/ .


## Backup security audit and upgrade

The audit-hardened installer examines the declared Compose model and all existing containers labeled with the deployment's project (including stopped optional services and orphans). It rejects exposure of private backups, configuration or installed host code; shadowing the sanitized status path; Docker socket mounts, privileged or host-PID containers and selected dangerous capabilities/devices; and custom volume drivers/options that can disguise a host bind mount. Resolve rejected configurations locally before installing. This is a conservative compatibility boundary, not a general audit of all other workloads on the Docker host. Administrators with root/Docker privileges remain trusted. The standard Compose deployment is supported.

All archive, private metadata and lock opens check type, owner, mode and link count; writable non-sticky ancestors are refused. Manual and signed-updater dumps require a private owned destination; file and directory entries are synchronized before success is reported. The updater refuses symlink or writable lock/key state and prunes only its own strictly named private single-link old archives. The scheduled runner terminates its helper process group on timeout, and stale running metadata without an active operation lock is reported as interrupted/failed without waiting for the time limit. A recovery rehearsal pins the local PostgreSQL image ID and disables container logging, and removes only its verified disposable container ID. Archive snapshots are retained through a private FD, not a public path. Public readers reject duplicate JSON keys and hardlinked observations.

Install the approved application revision before rerunning the installer. Existing root-only configuration and backup state are preserved; the new restic relay module is installed before the external wrapper. A changed identity scheme can require a new offsite transfer and can resend an existing incident after upgrade. Offsite/notification errors and timeouts do not prevent installation of local services. Do not copy secret files into the public status directory. Review any rejected custom unit, mount or driver rather than bypassing validation.

Remaining operational trust boundaries: root/Docker administrators, signed approved checkout and image provenance, host trust store, restic package security, remote server authorization and append-only settings, capacity and physical separation, remote retention, encryption-key escrow, and separate external host liveness. A networked integration test cannot establish production connectivity, delivery to a phone or disaster recovery. Database backups do not cover every application asset/configuration. Run a full offsite and application recovery drill on an independent host.


## Disaster recovery bundle (optional)

See [Disaster recovery runbook](DISASTER_RECOVERY.md). The existing installer also provisions the DR timer and monitor, without starting a capture unless the operator explicitly enables it. Existing database-only and restic backup schedules remain independent. An isolated DR rehearsal uses exact locally available image IDs and the returned encrypted bundle, not production volumes or archived deployment configuration. A replacement-host drill is still required.

Backup, rehearsal and automated updater operations require the local default Docker context, with no remote Docker environment override. The installer also protects the configured updater state and daemon data root from declared or live container mounts.

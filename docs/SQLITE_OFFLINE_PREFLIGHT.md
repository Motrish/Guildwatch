# Offline SQLite to PostgreSQL migration (#172)

Rehearse with an isolated copy and a dedicated, empty PostgreSQL database. The importer requires the current SQLite schema. If an older copy needs upgrading, boot the matching Guildwatch release with that copy in a disposable environment. Keep the original backup for recovery. Use the same release for the target application and database schema.

1. Select the maintenance window and record when writes stop. Pause the host updater and acquire its state-directory lock before creating `migration-in-progress` in that directory. Stop the web service, Discord bot, worker and any external writers. Confirm all writers have stopped before taking the final backup.
2. Save the existing Compose configuration and secrets privately. Create the SQLite backup with the SQLite backup API. Keep the existing database volume and its backup. Copy any filesystem data required by Guildwatch separately.
3. Provision a dedicated PostgreSQL database with no application processes connected. Keep the DSN in a private file. The dry run runs the complete import and checksum verification inside a rolled-back transaction. Inspect the result, then repeat against the same empty database with `--apply`.

```sh
python -m scripts.sqlite_migration_preflight /isolated/calendar.db --backup /isolated/backup.db
python -m scripts.sqlite_to_postgres /isolated/backup.db --dsn-file /isolated/postgres-url
python -m scripts.sqlite_to_postgres /isolated/backup.db --dsn-file /isolated/postgres-url --apply
```

The importer validates integrity and foreign keys in SQLite and writes all PostgreSQL rows in dependency order. Counts and order-independent typed checksums must match before commit. The importer keeps IDs, JSON text, Unicode, binary logos and timestamps, and advances PostgreSQL identity sequences. It rejects a populated target and rejects unmapped legacy tables containing data. Any failure rolls back the import and PostgreSQL DDL. Keep checksum reports private alongside the SQLite backup.

4. Record backup and restore times. Start the new backend in a restricted environment. Check existing Battle.net sessions, login and refresh, Discord configuration and signup flows, raid data, diagnostics and public and private feeds. Take a verified PostgreSQL backup before admitting new writes.
5. Record the last confirmed committed write in the source and the timestamp at which the restored service is available. Compare the observed recovery-point and recovery-time results with the operator's agreed targets before reopening. Keep the updater paused until its deployment and PostgreSQL backup flow have been approved.

## Rollback

Before PostgreSQL accepts new writes, stop the new services and start the previous configuration against the preserved SQLite volume. Validate health, a known login, one raid and a feed before reopening. If PostgreSQL has accepted writes, preserve a PostgreSQL backup and use a verified PostgreSQL restore or a deliberate reconciliation of the new writes before switching back. Restoring the old SQLite snapshot would otherwise lose those changes.

The importer rejects additional target relations even if they are empty: only tables defined by the versioned PostgreSQL schema are accepted. CI reports synthetic backup and import/start elapsed time and rehearses reopening a separate SQLite copy. These timings and row-parity checks are not a target-host RPO/RTO guarantee; the representative restore and operator objectives are still required.

## Docker rehearsal on the target host

Use a separate checkout on the Linux Docker host. Leave the running installation
on its current branch. The example uses its existing /docker/Guildwatch directory.
Run the commands as a user with local Docker access. The image build downloads
packages. The rehearsal itself runs with networking disabled, no host ports,
no application credentials from the environment, two CPUs and a 2 GiB limit.
Keep enough free Docker storage for the input, two databases, WAL and the
archive. The script runs only committed code from the candidate's HEAD.

```bash
git clone --single-branch --branch feature/postgres-phase7-benchmark \
  https://github.com/Motrish/Guildwatch.git /docker/Guildwatch-staging
cd /docker/Guildwatch-staging
git rev-parse HEAD
umask 077
bash scripts/staging-restore.sh --compose /docker/Guildwatch
```

Check the revision against the reviewed PR before running. For another Compose
project name, set COMPOSE_PROJECT_NAME to the name used when it was started.
The script checks the running web container's database settings and mounts
only its named /data volume read-only. SQLite's backup API takes a snapshot
including committed WAL data. A read lock can briefly delay writes. Schedule
the test outside peak hours. No service is stopped, restarted or upgraded.
If the volume uses a custom path or the read-only snapshot fails, use a
standalone SQLite backup from the existing backup process.

```bash
bash scripts/staging-restore.sh --backup /isolated/backup.db
```

Use a closed backup produced with the SQLite backup API. Never copy just the
main file of an active WAL database. The backup mode streams the file through
stdin to the isolated container after the build. Both paths use PostgreSQL 17,
a private temporary volume removed with the container and the archive checks
below. No durable backup is created. The built image contains committed code
only. A zero exit status and a complete JSON report with the expected candidate,
source_kind, parity and post_import_write_recovered confirm the rehearsal.
Record the report privately. For example, append `> "$(mktemp ./restore-XXXXXXXX.json)"`
to a command and check its exit status before using the report. Keep live QA
and recovery targets separate. A failed rehearsal must never trigger cutover.

## Rehearse the full archive restore without a target DSN (#172, #176)

Use a **trusted, offline SQLite copy** in an isolated Linux staging environment
with a non-root user, Python dependencies from requirements.txt and
requirements-postgres.txt, and PostgreSQL 16+ server and client tools from the
same installation. Remove inherited PG* environment variables. Reserve space
in /tmp for the private SQLite backup, database cluster with two databases,
WAL and archive. Use the same PostgreSQL major version as the target host.

```sh
umask 077
python -m scripts.rehearse_restore /isolated/backup.db \
  --pg-bin "$(pg_config --bindir)" > /isolated/restore-result.json
```

The command creates a new temporary PostgreSQL cluster on a random loopback
port with a one-time SCRAM password. It checks the server data directory and
uses no configured application DSN. It verifies a private SQLite backup,
compares a rolled-back dry run with the committed import, adds a test write
and runs pg_dump in custom format. It restores into a second empty database
with pg_restore in a single transaction. It reads back and removes the test
write from that second database, compares every table including migration
history and all sequence values and is_called flags, then starts the Flask
test client against the recovered database with external workers disabled.
The source stays read-only. The temporary cluster, archive and credentials
are removed on normal exit or a handled failure. This produces a measurement
report only. Keep an independent durable backup.

Require exit status zero, parity and post_import_write_recovered both true.
The time from pg_restore start through verification, application start,
health check and the first rendered login page is restore_to_login_ms.
The next 100 login requests measure warm Flask rendering without a reverse
proxy, network or live OAuth. The report omits row contents and hashes.
Production RPO and RTO remain null. Record the source write cutoff, last
recovered commit, service reopening time, operator targets and signoff in
the actual staging record. Verify live Battle.net, Discord, raid and feed
flows separately before authorizing any production change.

The rehearsal also reads the public events API 101 times. Its first request
and 100 warm requests use the recovered visibility settings. A private guild
can yield an empty public listing. The timing excludes JSON validation.
The Linux resource sample covers the app and one PostgreSQL backend during
the login and events probes. App memory is peak RSS since startup and backend
memory is sampled at the end. Neither figure measures the entire server.
Before backup, two connections contend for the disposable marker. The probe
checks pg_blocking_pids, records the observed wait from pg_locks.waitstart,
releases the owner and verifies the other connection reads the right value.
This deliberately induced lock wait is separate from workload latency.

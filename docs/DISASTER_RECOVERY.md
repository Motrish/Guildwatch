# Guildwatch disaster recovery runbook

## Scope and activation

Deploy the approved version, rerun the existing backup installer, and configure the optional restic REST/HTTPS repository as described in [Operations](OPERATIONS.md). On a different physical server, enforce append-only access for the upload credential and retain independent administrator access. The DR job is disabled until root creates /etc/guildwatch/dr.json (0600) with:

    {"enabled": true, "extra_files": []}

Use extra_files for explicit regular root-owned host configuration files (e.g. reverse proxy configuration and certificate files). Do not include checkout files or updater state other than its public verification key. Paths must be absolute, canonical, no symlinks or hard links, not writable by other users, at most 1 MiB per file; at most 64 extra files. Resolve externally managed symlinked certificates to reviewed regular files, and never include the restic repository password file, offline signing private key, or credentials not intended for this repository. No arbitrary directory walk is performed. The package includes sensitive database and application credentials: the remote encryption password, access control, and independent escrow are critical. No live secret should be pasted into a chat, CI log, Git or the web interface.

The installer provisions guildwatch-dr.service/timer and guildwatch-dr-monitor.service/timer. Weekly capture Saturday 03:00 UTC, persistent catch-up; monitor at minutes 02,17,32,47. First run after enabling:

    systemctl start guildwatch-dr.service
    systemctl start guildwatch-dr-monitor.service
    systemctl start guildwatch-backup-alerts.service
    systemctl list-timers --all 'guildwatch-dr*'
    journalctl -u guildwatch-dr.service -u guildwatch-dr-monitor.service -n 50 --no-pager

The DR job takes the existing updater lock while capturing and the local backup lock while taking its new logical dump and bracketing asset scans. It does not stop or recreate production services. A changed asset file set/content or changed captured configuration, source revision, service container identity, or captured database credential detected during capture fails the attempt. This is an online consistency check, **not an atomic database/filesystem snapshot**. If the application changes an asset and reverts it between scans or changes a cross-store reference independently, this cannot prove transactional consistency. For strict incident RPO, independently arrange a quiesced backup window for all writers and validate business data. The ordinary six-hour DB backup remains the more recent database-only option; do not combine it blindly with older assets or keys.

## What is in the package

| Member | Scope |
| --- | --- |
| database.dump | New logical PostgreSQL dump (roles recreated separately), including session secret, guild/API credentials, OAuth/configuration tables |
| assets.tar | Contents of the standard shared /data volume, regular files/directories only |
| db-admin, db-app | Exact PostgreSQL role password files; both tested against the original DB via its internal Compose network address and the isolated restored cluster via mandatory SCRAM loopback authentication |
| compose.json | Private rendered Compose model for review; may contain credentials |
| configuration.tar | Active Compose files, file-backed Compose inputs, checkout .env if present, backup.env, ntfy.json, dr.json, provisioned updater verification public key, explicitly selected extra files; numbered files and private paths.json |
| source.tar | Exact tracked source at the reviewed checkout revision |
| images.tar | Local Docker image exports of the running deployment services (no pulls) |
| manifest.json | Revision, pinned image IDs, per-member SHA-256 and sizes |

The generated app_connection URL is regenerated from the recovered app password. PGDATA is not copied. The standard four named volumes are required; unexpected storage or services are rejected. Stopped optional service images are not guaranteed to be present in the archive; rebuild from the archived source or use a reviewed equivalent image. The source and image captures are recorded separately; a source revision does not cryptographically attest to the running image build. The automatic verifier checks saved image config hashes and whole-member hashes; CI additionally loads the captured image archive on its disposable Docker daemon. The scheduled production-host rehearsal deliberately does not load archived images into the production Docker daemon or execute archived Compose configuration.

The restic password and REST credentials are **not** included from restic.json. Store repository endpoint, read/recovery credentials, encryption password and any needed CA material in an independent offline/secure password store. Keep the release signing private key off the application host; escrow it independently if required. DNS, reverse proxy, firewall, TLS, systemd, network and host-level settings outside the captured explicit files, plus upstream service access, are the operator's responsibility. The installer and shipped units are in source.tar. Root/Docker access remains trusted.

## Security and verification

The bundle is staged as plaintext only in a dedicated 0700 subdirectory of the private backup directory, with 0600 files. Use encrypted host storage if at-rest protection during staging is required. No package is published locally to the website, no raw archive data or paths are logged, and no secret is placed in the public status file. The package is streamed to restic with tag guildwatch-disaster-recovery, filename /guildwatch-dr.tar. The existing authenticated TLS relay and remote non-deletion policy apply. The snapshot is read back for hash/length verification and then independently retrieved to the private staging directory. A strict tar reader rejects traversal, duplicate members, links, sparse or special files, oversized TAR extension metadata, excessive hidden header nesting and incomplete or nonzero trailers. It validates every manifest member before the isolated rehearsal. Docker image config hashes must be found in canonical Docker/OCI configuration locations. The live mount inventory must match the declared project, including actual named-volume identity and read-only flags, at capture boundaries.

The automatic rehearsal uses pinned, already-installed PostgreSQL and web image IDs. It creates a new networkless database container and a web container sharing only its loopback namespace, with no production volumes, no bind mounts, no published ports, no external OAuth/Discord calls, no worker/bot startup, no production Compose file execution. It recreates the two saved role passwords, requires SCRAM TCP authentication with both an incorrect-password rejection and a correct-password success for each role, restores in a transaction, checks all public tables for readability and valid indexes/session secret, restores normalized assets to an anonymous volume as application UID and compares file hashes. It imports the application and verifies /health through Flask's test client. Disposable resources are removed by verified container IDs. Cleanup markers allow the next admitted run to remove its own abandoned containers after an abrupt interruption. The service never performs a production restore. A host crash can leave private staging files or disposable volumes until cleanup succeeds; removing a file is not secure erasure on SSDs/snapshots.

The per-package cap is 8 GiB; staging/retrieval/extraction may require multiple copies, plus Docker restore capacity. Keep ample disk headroom (streaming capture reserves 512 MiB on its filesystem; this is not a host-wide quota). The service timeout is four hours; each restic transfer/read-back/retrieval has its own existing 45-minute timeout. A larger deployment requires an explicitly reviewed size/time/bandwidth policy. Status is stale after 8 days and public monitor output stale after 20 minutes. ntfy alarms include DR failures and recovery notices if configured. A successful latest proof is not proof of continuous remote availability. No new application endpoint or write access is introduced.

## Independent host recovery procedure (operator supervised)

1. On a clean isolated replacement host, provision Linux, Docker/Compose, Python 3.11+, trusted CA and patched restic. Recover the restic endpoint, read credentials and password from independent escrow. Do not start production DNS, reverse proxy, Discord or worker.
2. With the escrowed restic environment configured securely (not secrets in shell arguments), list snapshots: restic snapshots --host guildwatch --tag guildwatch-disaster-recovery. Choose the exact reviewed snapshot ID. Use a private, encrypted filesystem with enough free space:

       umask 077
       install -d -m 0700 /var/backups/guildwatch-recovery
       restic dump SNAPSHOT_ID /guildwatch-dr.tar > /var/backups/guildwatch-recovery/guildwatch-dr.tar

   Do not use an untrusted repository or unreviewed archive. The restic cryptographic verification authenticates data against the repository key; independent source/signature/image provenance must also be verified.

3. Obtain the reviewed Guildwatch DR verifier from a trusted checkout/release (do not execute code from the unverified archive). From that checkout:

       python3 scripts/disaster-recovery.py extract \
         --package /var/backups/guildwatch-recovery/guildwatch-dr.tar \
         --destination /var/backups/guildwatch-recovery/verified

   The destination must be new, private and below an existing private directory. The extractor verifies the manifest, image config identities, normalized assets and private configuration mapping. It never writes to archived absolute paths. Review manifest.json and configuration.tar's extracted config-verified/paths.json locally; do not display their contents in logs or support chats. Keep all extracted data private.

4. Only on the independent recovery Docker daemon, review the image/source provenance, import images.tar with docker image load, verify exact image IDs against manifest.json and tag them for the reviewed deployment; verify exported layers can be loaded. Alternatively rebuild from the independently approved source archive, with reviewed dependencies, and record differences. Restore reviewed source and Compose configuration to the new checkout; adapt all absolute paths/ports, leave DR timers and external services disabled. Recreate explicit host configurations and certificates with original appropriate owner/mode, do not blindly copy numbered config files or run the archived Compose model. Restore the escrowed updater trust configuration only after reviewing the signing key.
5. Before any actual deployment, run the independent application rehearsal against the retrieved package after loading the approved images. Use a dedicated new private scratch directory on the independent host:

       install -d -m 0700 /var/backups/guildwatch-recovery/rehearsal
       python3 scripts/disaster-recovery.py rehearse-package \
         --package /var/backups/guildwatch-recovery/guildwatch-dr.tar \
         --directory /var/backups/guildwatch-recovery/rehearsal

   This command creates/removes only its own isolated containers and work directory and reports the verified table and asset counts. It does not configure or start a production deployment.

6. Provision new empty standard volumes. Initialize PostgreSQL using restored db-admin/db-app files in db_secrets (owner matching the PostgreSQL image's postgres user, 0400); regenerate app_connection via the reviewed postgres-start.sh. Confirm the target database is empty, the target Docker project and host are independent, and DB credentials authenticate. Restore the dump as guildwatch into the new database using pg_restore --single-transaction --exit-on-error. Never perform this step against an existing production DB. Restore assets-safe.tar to the new assets volume as UID 10001, not an arbitrary host path. Compare the manifest and verify roles, schema, tables and asset contents. Start only web with an isolated network and no exposed port; verify /health and application workflows without contacting live upstream services.
7. Verify real login, member/calendar/raid/armory workflows with a controlled test configuration; separately check OAuth, Discord, proxy/TLS, jobs, external backups and ntfy only when an authorized maintenance/cutover window permits. Record timestamps, tested snapshot ID in private documentation, missing files, key recovery, actual RPO/RTO, and rollback plan. Switch traffic only after explicit operator approval.

The automatic rehearsal is stronger than database-only verification but does not execute this complete replacement-host procedure, load saved images into a new daemon, restore external services, or prove incident RPO/RTO. Those remain explicit acceptance gates.

## Retention and operations

Apply a separately approved remote retention policy on the independent backup administration host. The database-only and DR tags must be handled separately (different cadences and filename paths). Example review-only command:

    restic forget --host guildwatch --tag guildwatch-disaster-recovery --group-by host,paths,tags --keep-weekly 12 --keep-monthly 12 --dry-run

Never run forget/prune via the uploader; use protected copies/time-window retention and actual server-side append-only configuration. Monitor remote capacity. Remove or disable dr.json to disable future captures without deleting snapshots. No automatic production rollback, deletion, or release approval is included.

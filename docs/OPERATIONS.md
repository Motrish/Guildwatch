# Operations, updates and recovery

## Diagnostics

Use /health for database readability and Control Center system diagnostics for local worker and integration observations. Check service status and sanitized logs:

    docker compose ps
    docker compose logs --tail=100 guildwatch
    docker compose logs --tail=100 discord-bot

Check HTTPS origin, exact OAuth callback, proxy forwarding, allowed hosts and API credentials for failed login. Never post raw OAuth callback URLs, tokens, private ICS URLs or database files. A healthy web process does not prove Discord or Blizzard connectivity.

## Backup

Before upgrades, store a consistent SQLite online backup and separately protect .env, Compose project settings, reverse proxy and public verification key. The following command assumes the default DB path. Use a protected operator directory and umask 077:

    umask 077
    mkdir -p backups
    backup=$(mktemp backups/calendar-XXXXXXXX.db)
    if docker compose exec -T guildwatch python -c '
    import sqlite3, tempfile, shutil, sys
    from pathlib import Path
    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / "backup.db"
        src = sqlite3.connect("file:/data/calendar.db?mode=ro", uri=True)
        dst = sqlite3.connect(path)
        src.backup(dst)
        assert dst.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        dst.close()
        src.close()
        with path.open("rb") as f:
            shutil.copyfileobj(f, sys.stdout.buffer)
    ' > "$backup" && test -s "$backup"; then
        printf 'Backup saved: %s\n' "$backup"
    else
        rm -f -- "$backup"
        exit 1
    fi

Adapt for a custom GUILDWATCH_DB (legacy GUILDSYNC_DB). Keep an encrypted off-host copy, document retention and test restoration separately. Never copy a live SQLite file alone while WAL writes may be pending.

## Recovery

Disable automatic updates first. Restore a copy to an isolated Compose project/volume on a separate host, with external integrations disabled or test-only credentials and a separate HTTPS origin. Stop all writers before replacing a database. Preserve current DB/WAL and configuration before any operator-approved recovery. Restore the backup with the container UID 10001 and private permissions, then validate integrity, application startup, guild/character counts, signups, permissions and privacy deletion obligations. Do not expose a restored production backup publicly. Measure RPO/RTO and document #48. Do not run docker compose down -v against production.

## Signed updates

The legacy host updater must require successful main push CI and detached RSA approval for the exact commit. The private key belongs only on an independent trusted signing workstation. Verify the public key fingerprint out of band. The updater and signer use Motrish/Guildwatch. Follow [repository migration](REPOSITORY_MIGRATION.md) and [service migration](SERVICE_MIGRATION.md); live signed-update acceptance (#47) remains mandatory. Do not bypass these gates. See README signed automatic updates. Keep the same Compose project and volume. A failed deployment can restore previous code/images but cannot automatically undo schema changes or database writes.

## Acceptance

Test backup/restore, unsigned update refusal, wrong signature, failed health, rollback and supported upgrade paths on a disposable instance. Record commit, environment and sanitized evidence in #47/#48/#107. No live test is claimed by this document.

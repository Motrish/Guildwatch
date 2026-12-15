"""Rehearse SQLite -> PostgreSQL -> custom archive -> second database locally."""
import argparse
import json
import os
import secrets
import signal
import socket
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo

from scripts.sqlite_migration_preflight import backup, row_digest
from scripts.sqlite_to_postgres import VERSION_TABLE, checksum, migrate

ROOT = Path(__file__).resolve().parents[1]


def elapsed(start):
    return round((time.monotonic() - start) * 1000, 2)


@contextmanager
def cluster(directory, binaries):
    """Use a private cluster with a one-time credential and loopback listener."""
    data = directory / "pgdata"
    env = {"PATH": os.defpath, "HOME": str(directory), "LC_ALL": "C"}
    user = "gw_" + secrets.token_hex(8)
    password = secrets.token_hex(32)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    pwfile = directory / "init-password"
    pgpass = directory / "pgpass"
    pwfile.write_text(password + "\n", encoding="ascii")
    pgpass.write_text(f"127.0.0.1:{port}:*:{user}:{password}\n", encoding="ascii")
    pgpass.chmod(0o600)
    params = dict(host="127.0.0.1", port=port, user=user, connect_timeout=3,
                  passfile=str(pgpass), require_auth="scram-sha-256", sslmode="disable")
    with (directory / "postgres.log").open("wb") as log:
        def command(name, *args):
            subprocess.run([binaries / name, *args], env=env, cwd=directory, check=True,
                           stdin=subprocess.DEVNULL, stdout=log, stderr=log)

        command("initdb", "-D", data, "-U", user, "--auth=scram-sha-256", "--pwfile", pwfile,
                "--encoding=UTF8", "--no-locale")
        server = subprocess.Popen([binaries / "postgres", "-D", data, "-k", "",
                                   "-h", "127.0.0.1", "-p", str(port)], cwd=directory, env=env,
                                  stdin=subprocess.DEVNULL, stdout=log, stderr=log)
        try:
            deadline = time.monotonic() + 30
            while server.poll() is None:
                try:
                    db = psycopg.connect(dbname="postgres", autocommit=True, **params)
                except psycopg.OperationalError:
                    if time.monotonic() >= deadline:
                        raise
                    time.sleep(.1)
                    continue
                with db:
                    if Path(db.execute("SHOW data_directory").fetchone()[0]).resolve() != data.resolve():
                        raise RuntimeError("Unexpected cluster")
                    db.execute("CREATE DATABASE gw_import")
                    db.execute("CREATE DATABASE gw_recovered")
                break
            else:
                raise RuntimeError("Local cluster startup failed")
            yield command, make_conninfo(dbname="gw_import", **params), make_conninfo(dbname="gw_recovered", **params)
        finally:
            if server.poll() is None:
                server.send_signal(signal.SIGINT)
                try:
                    server.wait(timeout=30)
                except subprocess.TimeoutExpired:
                    server.kill()
                    server.wait()


def inventory(dsn):
    with psycopg.connect(dsn) as db:
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        tables = {}
        for name, in db.execute("SELECT tablename FROM pg_tables WHERE schemaname='public'"):
            with db.cursor(name="restore_rows") as cursor:
                cursor.execute(sql.SQL("SELECT * FROM public.{}").format(sql.Identifier(name)))
                tables[name] = checksum([row_digest(row) for row in cursor])
        sequences = {}
        for name, in db.execute("SELECT sequencename FROM pg_sequences WHERE schemaname='public'"):
            query = sql.SQL("SELECT last_value,is_called FROM public.{}").format(sql.Identifier(name))
            sequences[name] = db.execute(query).fetchone()
        return tables, sequences, db.info.server_version


def probe():
    """Run in a fresh process with external jobs disabled. Never follow redirects."""
    from app import app, connect
    from scripts.benchmark_database import summarize
    app.config.update(TESTING=True)
    client = app.test_client()
    with connect() as db:
        if not isinstance(db, psycopg.Connection) or db.info.dbname != "gw_recovered":
            raise RuntimeError("Unexpected application database")
    if client.get("/health").get_json()["status"] != "ok":
        raise RuntimeError("Health check failed")
    samples = []
    for index in range(101):
        start = time.monotonic()
        response = client.get("/login")
        if response.status_code != 200 or not response.get_data():
            raise RuntimeError("Login page unavailable")
        samples.append(elapsed(start))
        if index == 0:
            ready = time.monotonic()
    print(json.dumps({"first_ms": samples[0], "warm": summarize(samples[1:]), "ready": ready}))


def rehearse(source, binaries):
    # libpq can override even an explicit host via PGHOSTADDR or a service.
    if any(key.startswith("PG") for key in os.environ):
        raise ValueError("Remove inherited PostgreSQL settings before running")
    report = {"started_utc": datetime.now(timezone.utc).isoformat(), "scope": "local_rehearsal",
              "production_rpo_seconds": None, "production_rto_seconds": None}
    with tempfile.TemporaryDirectory(prefix="gw-restore-", dir="/tmp") as tmp:
        directory = Path(tmp)
        offline = directory / "offline.db"
        archive = directory / "backup.dump"
        start = time.monotonic()
        backup(source, offline)
        report["sqlite_backup_ms"] = elapsed(start)
        with cluster(directory, binaries.resolve(strict=True)) as (command, target, recovered):
            start = time.monotonic()
            expected = migrate(offline, target)
            report["dry_run_ms"] = elapsed(start)
            start = time.monotonic()
            if migrate(offline, target, apply=True) != expected:
                raise ValueError("Dry-run parity failed")
            report["import_ms"] = elapsed(start)
            before = inventory(target)
            if {k: v for k, v in before[0].items() if k != VERSION_TABLE} != expected:
                raise ValueError("Committed import parity failed")
            # Model a confirmed post-cutover write in the disposable DB only.
            marker = secrets.token_hex(16)
            with psycopg.connect(target) as db:
                db.execute("INSERT INTO portal_config(name,value) VALUES (%s,%s)", ("restore_" + marker, marker))
            start = time.monotonic()
            command("pg_dump", "--format=custom", "--file", archive, "--dbname", target)
            report["pg_dump_ms"] = elapsed(start)
            report["archive_bytes"] = archive.stat().st_size
            start = time.monotonic()
            command("pg_restore", "--single-transaction", "--exit-on-error", "--dbname", recovered, archive)
            report["pg_restore_ms"] = elapsed(start)
            with psycopg.connect(recovered) as db:
                row = db.execute("DELETE FROM portal_config WHERE name=%s RETURNING value", ("restore_" + marker,)).fetchone()
                if row != (marker,):
                    raise ValueError("Committed probe missing")
            report["post_import_write_recovered"] = True
            if inventory(recovered) != before:
                raise ValueError("Archive parity failed")
            report.update(tables=len(expected), rows=sum(t["rows"] for t in expected.values()),
                          sequences=len(before[1]), postgres_version=before[2], parity=True)
            env = {"PATH": os.defpath, "GUILDWATCH_DB_BACKEND": "postgresql",
                   "GUILDWATCH_DATABASE_URL": recovered, "GUILDWATCH_WORKER_MODE": "external"}
            result = subprocess.run([sys.executable, "-c", "from scripts.rehearse_restore import probe; probe()"],
                                    cwd=ROOT, env=env, capture_output=True, check=True, timeout=120)
            report["login_page"] = json.loads(result.stdout)
            report["restore_to_login_ms"] = round((report["login_page"].pop("ready") - start) * 1000, 2)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="Offline SQLite copy")
    parser.add_argument("--pg-bin", required=True, type=Path, help="PostgreSQL server and client binary directory")
    args = parser.parse_args()
    try:
        report = rehearse(args.source, args.pg_bin)
    except Exception as exc:
        # Never output row values, connection strings or logs from a real copy.
        stage = Path(exc.cmd[0]).name if isinstance(exc, subprocess.CalledProcessError) else "verification"
        parser.exit(1, f"Rehearsal failed during {stage} ({type(exc).__name__})\n")
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()

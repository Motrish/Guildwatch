"""Run the application regression suites unchanged against an isolated PostgreSQL schema."""
import os
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

from psycopg import connect, sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

ROOT = Path(__file__).resolve().parents[1]
def main():
    dsn = os.environ["GUILDWATCH_TEST_POSTGRES_DSN"]
    if conninfo_to_dict(dsn).get("dbname") != "guildwatch_test":
        raise SystemExit("Use a dedicated guildwatch_test database")
    schema = "gw_app_" + uuid.uuid4().hex
    with tempfile.TemporaryDirectory(prefix="gw-assets-") as assets, connect(dsn, autocommit=True) as db:
        db.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        try:
            env = dict(os.environ, GUILDWATCH_ASSET_DIR=assets, PYTHONPATH=os.pathsep.join((str(ROOT), str(ROOT / "tests"))))
            env.pop("GUILDWATCH_DATABASE_URL_FILE", None)
            env["GUILDWATCH_DATABASE_URL"] = make_conninfo(dsn, options="-c search_path=" + schema)
            if sys.argv[1:] == ["--browser"]:
                command = [sys.executable, str(ROOT / "tests" / "browser_mobile.py")]
            else:
                arguments = ["-v", *sys.argv[1:]] if sys.argv[1:] else ["discover", "-s", "tests", "-v"]
                command = [sys.executable, "-m", "unittest", *arguments]
            return subprocess.call(command, cwd=ROOT, env=env)
        finally:
            db.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))


if __name__ == "__main__":
    sys.exit(main())

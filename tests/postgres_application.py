"""Run the application regression suites unchanged against an isolated PostgreSQL schema."""
import os
import subprocess
import sys
import uuid
from pathlib import Path

from psycopg import connect, sql
from psycopg.conninfo import make_conninfo

ROOT = Path(__file__).resolve().parents[1]
SUITES = (
    "portal", "character_history", "diagnostics", "discord_dm_reminders", "discord_guests",
    "discord_main_context", "discord_nickname_sync", "discord_rank_sync", "features",
    "raid_main_context", "raid_plan", "raid_series", "theme_contrast", "wishlist",
)


def main():
    dsn = os.environ["GUILDWATCH_TEST_POSTGRES_DSN"]
    schema = "gw_app_" + uuid.uuid4().hex
    with connect(dsn, autocommit=True) as db:
        db.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        try:
            env = dict(os.environ, GUILDWATCH_DB_BACKEND="postgresql", PYTHONPATH=os.pathsep.join((str(ROOT), str(ROOT / "tests"))))
            env.pop("GUILDWATCH_DATABASE_URL_FILE", None)
            env["GUILDWATCH_DATABASE_URL"] = make_conninfo(dsn, options="-c search_path=" + schema)
            if sys.argv[1:] == ["--browser"]:
                command = [sys.executable, str(ROOT / "tests" / "browser_mobile.py")]
            else:
                arguments = sys.argv[1:] or ["test_" + suite for suite in SUITES]
                command = [sys.executable, "-m", "unittest", "-v", *arguments]
            return subprocess.call(command, cwd=ROOT, env=env)
        finally:
            db.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))


if __name__ == "__main__":
    sys.exit(main())

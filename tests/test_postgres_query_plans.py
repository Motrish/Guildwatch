"""Native query-plan regressions using isolated, synthetic PostgreSQL data."""
import os
import unittest
from unittest.mock import patch, Mock

from database import PostgreSQLBackend
from postgres_schema import initialize


def plan_nodes(plan):
    yield plan
    for child in plan.get("Plans", []):
        yield from plan_nodes(child)


@unittest.skipUnless(os.environ.get("GUILDWATCH_TEST_POSTGRES_DSN"),
                     "isolated PostgreSQL service required")
class NativeQueryPlanTests(unittest.TestCase):
    def setUp(self):
        import uuid
        import psycopg
        from psycopg import sql
        from psycopg.conninfo import make_conninfo
        dsn = os.environ["GUILDWATCH_TEST_POSTGRES_DSN"]
        schema = "gw_plan_" + uuid.uuid4().hex
        admin = psycopg.connect(dsn, autocommit=True)
        self.addCleanup(admin.close)
        admin.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        self.addCleanup(lambda: admin.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema))))
        self.backend = PostgreSQLBackend(make_conninfo(dsn, options="-c search_path="+schema))
        self.addCleanup(self.backend.close)
        initialize(self.backend)

    def test_selective_runtime_queries_use_native_indexes(self):
        with self.backend.connect() as db:
            db.execute("INSERT INTO users(id,username,password) VALUES (1,'plan-fixture','')")
            db.execute("""INSERT INTO snapshots
                SELECT 'realm', 'guild-'||n, 1, '{}' FROM generate_series(1,5000) n""")
            db.execute("""INSERT INTO event_signups
                SELECT 'g', 'event-'||e, u, 'char-'||u, 'Fixture', 'R', 6, ''
                FROM generate_series(1,500) e CROSS JOIN generate_series(1,10) u""")
            db.execute("""INSERT INTO web_sessions
                SELECT 'digest-'||n,1,9999999999,1,'fixture' FROM generate_series(1,5000) n""")
            db.execute("""INSERT INTO armory_sections
                SELECT 'eu','character-'||n,'professions',1,'{}'
                FROM generate_series(1,5000) n""")
            for table in ("snapshots","event_signups","web_sessions","armory_sections"):
                db.execute("ANALYZE "+table)
            queries = (
                ("snapshot", """SELECT payload,exported FROM snapshots WHERE
                  translate(realm,'ABCDEFGHIJKLMNOPQRSTUVWXYZ','abcdefghijklmnopqrstuvwxyz')=translate(%s,'ABCDEFGHIJKLMNOPQRSTUVWXYZ','abcdefghijklmnopqrstuvwxyz')
                  AND translate(guild,'ABCDEFGHIJKLMNOPQRSTUVWXYZ','abcdefghijklmnopqrstuvwxyz')=translate(%s,'ABCDEFGHIJKLMNOPQRSTUVWXYZ','abcdefghijklmnopqrstuvwxyz')""",
                 ("REALM","GUILD-42"),1,{"snapshots_realm_guild_ascii_unique"}),
                ("raid", "SELECT * FROM event_signups WHERE guild_id=%s AND event_id=%s",
                 ("g","event-42"),10,{"event_signups_pkey","event_signups_guild_id_event_id_character_key_key"}),
                ("session","SELECT user_id FROM web_sessions WHERE digest=%s AND expires>%s AND verified=1",
                 ("digest-42",1),1,{"web_sessions_pkey"}),
                ("armory","SELECT payload FROM armory_sections WHERE region=%s AND slug=%s AND section=%s",
                 ("eu","character-42","professions"),1,{"armory_sections_pkey"}),
            )
            for label, query, args, count, indexes in queries:
                with self.subTest(query=label):
                    plan = db.execute("EXPLAIN (FORMAT JSON) "+query,args).fetchone()[0][0]["Plan"]
                    used = {node.get("Index Name") for node in plan_nodes(plan)}
                    self.assertTrue(used & indexes, (label,used))
                    self.assertEqual(len(db.execute(query,args).fetchall()),count)
                    print("PostgreSQL EXPLAIN",label,sorted(used & indexes))


class BackgroundLogTests(unittest.TestCase):
    def test_raid_series_error_does_not_log_database_values(self):
        import logging
        import raid_series
        logger=logging.getLogger("guildwatch.test.series")
        marker="sensitive-fixture-value"
        with patch("raid_series.tick",side_effect=RuntimeError(marker)), self.assertLogs(logger,level="WARNING") as logs:
            raid_series.run(Mock(side_effect=[True,False]),logger,Mock(),1024)
        self.assertIn("RuntimeError"," ".join(logs.output))
        self.assertNotIn(marker," ".join(logs.output))

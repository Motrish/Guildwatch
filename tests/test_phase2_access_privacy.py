"""Native Phase 2 authorization regressions in the CI-only PostgreSQL schema.

The rank revisions used here are synthetic transaction-local rows, not an
activation workflow. No HTTP/provider calls, release flag changes, real
accounts, or committed data changes. Every fixture is rolled back.
"""
import json
import os
import re
import time
import unittest
import uuid
from hashlib import sha256

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from werkzeug.exceptions import Conflict

import privacy
import rank_permissions as ranks


class Phase2AccessPrivacyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # The existing runner creates this random schema and supplies the DSN.
        # Reject any other database/schema before connecting or initializing.
        dsn = os.environ.get("GUILDWATCH_DATABASE_URL", "")
        args = conninfo_to_dict(dsn)
        match = re.fullmatch(r"-c search_path=(gw_app_[0-9a-f]{32})", args.get("options", ""))
        if args.get("dbname") != "guildwatch_test" or not match:
            raise RuntimeError("Run only via tests/postgres_application.py in the dedicated test schema")
        with psycopg.connect(dsn) as guard:
            if guard.execute("SELECT current_database(),current_schema()").fetchone() != (
                    "guildwatch_test", match[1]):
                raise RuntimeError("Unexpected test database/schema")
        # A second disposable schema avoids reading any other suite's fixtures
        # (in particular export_account scans native event provenance).
        schema = "gw_app_" + uuid.uuid4().hex
        with psycopg.connect(dsn, autocommit=True) as guard:
            guard.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))

        def drop_fixture_schema():
            with psycopg.connect(dsn, autocommit=True) as guard:
                guard.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))

        cls.addClassCleanup(drop_fixture_schema)
        cls.dsn = make_conninfo(dsn, options="-c search_path=" + schema)
        cls.schema = schema
        from database import PostgreSQLBackend
        from postgres_schema import initialize
        with PostgreSQLBackend(cls.dsn) as backend:
            initialize(backend)

    def setUp(self):
        self.db = psycopg.connect(self.dsn)
        self.addCleanup(self.db.close)
        self.addCleanup(self.db.rollback)
        self.assertEqual(self.db.execute("SELECT current_database(),current_schema()").fetchone(),
                         ("guildwatch_test", self.schema))
        self.prefix = "p2-" + uuid.uuid4().hex
        self.now = int(time.time())
        self.realm = "Forever:EU:PvE:Alliance"
        self.gid = self.prefix + "-a"
        self.other_gid = self.prefix + "-b"
        self.owner = self.user("owner")
        self.member = self.user("member")
        self.other = self.user("other")
        self.admin = self.user("admin", admin=1)
        for gid in (self.gid, self.other_gid):
            self.db.execute("""INSERT INTO guilds(id,realm,name,owner,approved,visibility,calendar,names,statuses)
                               VALUES (%s,%s,%s,%s,1,'private',1,1,1)""",
                            (gid, self.realm, gid, self.owner))
        self.db.execute("""INSERT INTO portal_config(name,value) VALUES ('site_guild',%s)
                           ON CONFLICT(name) DO UPDATE SET value=excluded.value""", (self.gid,))
        self.roster = []
        self.characters = {}
        self.add_character("High", 1)
        self.add_character("Low", 4)
        self.write_roster()
        self.db.execute("INSERT INTO bnet_access(guild_id,user_id,expires,rank) VALUES (%s,%s,%s,1)",
                        (self.gid, self.member, self.now + 3600))

    def user(self, label, admin=0):
        name = self.prefix + "-" + label
        uid = self.db.execute("""INSERT INTO users(username,password,admin)
                                 VALUES (%s,%s,%s) RETURNING id""",
                              (name, name + "-not-exported", admin)).fetchone()[0]
        self.db.execute("INSERT INTO bnet_identity(subject,user_id) VALUES (%s,%s)",
                        (name, uid))
        return uid

    def add_character(self, name, rank):
        cid = uuid.uuid4().int & ((1 << 62) - 1)
        key = name.casefold()
        slug = key
        self.characters[name] = cid
        self.roster.append(dict(id=cid, name=name, slug=slug, rank=rank))
        self.db.execute("INSERT INTO bnet_characters VALUES (%s,'eu',%s,%s,%s,%s)",
                        (self.member, cid, slug, name, self.now))
        self.db.execute("INSERT INTO bnet_claims VALUES (%s,%s,%s,'eu',%s)",
                        (self.gid, key, self.member, cid))
        self.db.execute("INSERT INTO character_claims VALUES (%s,%s,%s,%s)",
                        (self.gid, key, self.member, name))

    def write_roster(self):
        self.db.execute("""INSERT INTO bnet_rosters(guild_id,slug,enabled,fetched,payload)
                           VALUES (%s,%s,1,%s,%s) ON CONFLICT(guild_id)
                           DO UPDATE SET payload=excluded.payload,fetched=excluded.fetched""",
                        (self.gid, self.gid, self.now, json.dumps(self.roster)))

    def fixture_policy(self, high=2, low=1):
        # Deliberately do not call save(), commit_review() or any activation route.
        self.db.execute("INSERT INTO rank_permission_revisions VALUES (%s,1)", (self.gid,))
        for rank, level in ((1, high), (4, low)):
            self.db.execute("INSERT INTO rank_permissions VALUES (%s,%s,'events_read',%s)",
                            (self.gid, rank, level))
            self.db.execute("INSERT INTO rank_permissions VALUES (%s,%s,'events_edit',%s)",
                            (self.gid, rank, level))

    def test_role_main_switch_never_elevates_lower_rank(self):
        self.fixture_policy()
        for main in ("high", "low"):
            with self.subTest(main=main):
                self.db.execute("""INSERT INTO bnet_main VALUES (%s,%s,%s)
                                   ON CONFLICT(guild_id,user_id) DO UPDATE
                                   SET character_key=excluded.character_key""",
                                (self.gid, self.member, main))
                self.assertEqual(ranks.authoritative_rank(self.db, self.gid, self.member), (1, 4))
                self.assertIs(ranks.allows(self.db, self.gid, self.member, "events_read"), True)
                self.assertIs(ranks.allows(self.db, self.gid, self.member, "events_edit", 2), False)
                self.assertIs(ranks.allows(self.db, self.gid, self.member, "unknown_permission"), False)
        self.assertIs(ranks.allows(self.db, self.gid, self.other, "events_read"), False)

    def test_role_future_or_stale_lower_claim_fails_closed(self):
        self.fixture_policy(high=2, low=2)
        cid = self.characters["Low"]
        self.assertIs(ranks.allows(self.db, self.gid, self.member, "events_read"), True)
        for stamp in (self.now - 43201, self.now + 3600):
            with self.subTest(stamp=stamp):
                self.db.execute("UPDATE bnet_characters SET verified=%s WHERE user_id=%s AND character_id=%s",
                                (stamp, self.member, cid))
                self.assertIsNone(ranks.authoritative_rank(self.db, self.gid, self.member))
                self.assertIs(ranks.allows(self.db, self.gid, self.member, "events_read"), False)
        self.db.execute("UPDATE bnet_characters SET verified=%s WHERE user_id=%s AND character_id=%s",
                        (self.now, self.member, cid))
        self.assertIs(ranks.allows(self.db, self.gid, self.member, "events_read"), True)

    def test_role_duplicate_roster_id_cannot_be_used_as_authority(self):
        self.fixture_policy(high=2, low=2)
        self.assertIs(ranks.allows(self.db, self.gid, self.member, "events_read"), True)
        self.roster.append(dict(self.roster[1], rank=0))
        self.write_roster()
        self.assertIsNone(ranks.authoritative_rank(self.db, self.gid, self.member))
        self.assertIs(ranks.allows(self.db, self.gid, self.member, "events_read"), False)

    def test_ics_legacy_publication_is_not_a_bound_account_grant(self):
        self.assertIsNone(ranks.allows(self.db, self.gid, self.member, "events_read"))
        self.assertTrue(ranks.publication_allowed(self.db, self.gid, "events_read"))
        # Even a verified owner/admin cannot turn the legacy None into a grant.
        for uid in (self.member, self.owner, self.admin, self.other, None):
            with self.subTest(uid=uid):
                self.assertFalse(ranks.bound_calendar_allowed(self.db, self.gid, uid))
        self.fixture_policy()
        self.assertFalse(ranks.publication_allowed(self.db, self.gid, "events_read"))
        self.assertTrue(ranks.bound_calendar_allowed(self.db, self.gid, self.member))
        self.assertFalse(ranks.bound_calendar_allowed(self.db, self.gid, self.other))

    def test_ics_rechecks_live_calendar_site_membership_and_rank(self):
        self.fixture_policy()
        allowed = lambda: ranks.bound_calendar_allowed(self.db, self.gid, self.member)
        self.assertTrue(allowed())
        for column, disabled, enabled in (("calendar", 0, 1), ("approved", 0, 1)):
            with self.subTest(column=column):
                # Column names are from the fixed tuple above, never external input.
                self.db.execute(f"UPDATE guilds SET {column}=%s WHERE id=%s", (disabled, self.gid))
                self.assertFalse(allowed())
                self.db.execute(f"UPDATE guilds SET {column}=%s WHERE id=%s", (enabled, self.gid))
                self.assertTrue(allowed())
        self.db.execute("UPDATE portal_config SET value=%s WHERE name='site_guild'", (self.other_gid,))
        self.assertFalse(allowed())
        self.db.execute("UPDATE portal_config SET value=%s WHERE name='site_guild'", (self.gid,))
        self.assertTrue(allowed())
        self.db.execute("UPDATE bnet_access SET expires=%s WHERE guild_id=%s AND user_id=%s",
                        (self.now - 1, self.gid, self.member))
        self.assertFalse(allowed())
        self.db.execute("UPDATE bnet_access SET expires=%s WHERE guild_id=%s AND user_id=%s",
                        (self.now + 3600, self.gid, self.member))
        self.assertTrue(allowed())
        self.db.execute("""UPDATE rank_permissions SET level=0
                           WHERE guild_id=%s AND rank=4 AND permission='events_read'""", (self.gid,))
        self.assertFalse(allowed())

    def test_ics_missing_identity_or_wrong_guild_never_falls_back(self):
        self.fixture_policy()
        self.assertTrue(ranks.bound_calendar_allowed(self.db, self.gid, self.member))
        self.assertFalse(ranks.bound_calendar_allowed(self.db, self.other_gid, self.member))
        self.db.execute("DELETE FROM bnet_identity WHERE user_id=%s", (self.member,))
        self.assertFalse(ranks.bound_calendar_allowed(self.db, self.gid, self.member))

    def test_privacy_export_omits_feed_digests_and_foreign_markers(self):
        own_digest = sha256((self.prefix + "-own-bearer").encode()).hexdigest()
        other_digest = sha256((self.prefix + "-foreign-bearer").encode()).hexdigest()
        for uid, digest, name in ((self.member, own_digest, "High"),
                                  (self.other, other_digest, self.prefix + "-foreign-char")):
            self.db.execute("INSERT INTO personal_feeds VALUES (%s,%s,%s,%s,1)",
                            (digest, self.gid, uid, name))
            self.db.execute("INSERT INTO account_calendars VALUES (%s,%s,'all',1)",
                            (digest, uid))
        self.db.execute("INSERT INTO security_audit(stamp,actor,action,guild_id) VALUES (%s,%s,%s,%s)",
                        (self.now, self.member, f"role.assign.raid_leader.{self.other}", self.gid))
        self.db.execute("INSERT INTO security_audit(stamp,actor,action,guild_id) VALUES (%s,%s,%s,%s)",
                        (self.now, self.other, self.prefix + "-foreign-audit", self.gid))
        user = dict(id=self.member, username=self.prefix + "-member", admin=0,
                    subject=self.prefix + "-member")
        result = privacy.export_account(self.db, user)
        self.assertEqual(result["personal_feeds"], [dict(guild_id=self.gid, character="High", created=1)])
        self.assertEqual(result["account_calendars"], [dict(mode="all", created=1)])
        self.assertEqual(result["security_activity"], [
            dict(stamp=self.now, action="role.assign.raid_leader", guild_id=self.gid)])
        serialized = json.dumps(result)
        for forbidden in (own_digest, other_digest, self.prefix + "-foreign-char",
                          self.prefix + "-foreign-audit", self.prefix + "-other",
                          f"role.assign.raid_leader.{self.other}", self.prefix + "-member-not-exported"):
            self.assertNotIn(forbidden, serialized)

    def test_privacy_removal_is_scoped_to_native_event_and_exact_guild(self):
        def event(eid, source, owner):
            return dict(id=eid, source=source, creatorUserId=owner, creatorName="High",
                        raidLead="High", revision=3, participants=[dict(name="High"), dict(name="Other")])
        native = event("web-same", "web", self.member)
        imported = event("web-imported", "addon", self.member)
        nonnative_id = event("legacy-same", "web", self.member)
        other = event("web-same", "web", self.other)
        for gid, events in ((self.gid, [native, imported, nonnative_id]), (self.other_gid, [other])):
            self.db.execute("INSERT INTO snapshots VALUES (%s,%s,1,%s)",
                            (self.realm, gid, json.dumps(dict(events=events, exportedAt=1))))
        self.db.execute("INSERT INTO event_signups VALUES (%s,'web-same',%s,'high','High','D',8,'')",
                        (self.gid, self.member))
        # Same name and event ID in another guild is not this account's signup.
        self.db.execute("INSERT INTO event_signups VALUES (%s,'web-same',%s,'high','High','D',8,'')",
                        (self.other_gid, self.other))
        privacy.remove_event_references(self.db, self.member)
        rows = {r[0]: json.loads(r[1]) for r in self.db.execute(
            "SELECT guild,payload FROM snapshots WHERE realm=%s AND guild IN (%s,%s)",
            (self.realm, self.gid, self.other_gid))}
        changed = rows[self.gid]["events"][0]
        self.assertEqual(changed["participants"], [dict(name="Other")])
        self.assertNotIn("creatorUserId", changed)
        self.assertNotIn("creatorName", changed)
        self.assertEqual(changed["raidLead"], "")
        self.assertEqual(changed["revision"], 4)
        self.assertEqual(rows[self.gid]["events"][1:], [imported, nonnative_id])
        self.assertEqual(rows[self.other_gid]["events"][0], other)

    def test_privacy_protected_accounts_never_reach_deletion(self):
        # A nonadmin guild owner and a platform admin are both protected.
        for uid, label, admin in ((self.owner, "owner", 0), (self.admin, "admin", 1)):
            with self.subTest(uid=uid):
                user = dict(id=uid, username=self.prefix + "-" + label, admin=admin,
                            subject=self.prefix + "-" + label)
                self.assertTrue(privacy.protected_account(self.db, user))
                with self.assertRaises(Conflict):
                    privacy.delete_account(self.db, user)
                self.assertEqual(self.db.execute("SELECT admin FROM users WHERE id=%s", (uid,)).fetchone()[0],
                                 admin)
                self.assertIsNotNone(self.db.execute("SELECT 1 FROM bnet_identity WHERE user_id=%s",
                                                     (uid,)).fetchone())


if __name__ == "__main__":
    unittest.main()

import unittest
import json
import re
from app import app,connect
import test_portal as fixture
from raid_signup import guest_context,guest_respond,discord_respond
from werkzeug.exceptions import HTTPException

class DiscordGuestTests(unittest.TestCase):
    def setUp(self):
        fixture.PortalTest.setUp(self)
        self.addCleanup(fixture.PortalTest.clear_setup_config,self)
        fixture.PortalTest.login(self)
        self.server="123456789012345678";self.channel="223456789012345678";self.message="323456789012345678"
        self.actor="423456789012345678";self.other="523456789012345678"
        with connect() as db:
            db.execute("INSERT INTO portal_config VALUES ('site_guild','g1')")
            db.execute("INSERT INTO character_claims VALUES ('g1','main',1,'Main')")
            db.execute("INSERT INTO discord_config(guild_id,server_id,raid_channel,enabled) VALUES ('g1',?,?,1)",(self.server,self.channel))
        csrf=re.search(r'name="csrf" value="([^"]+)"',self.c.get("/guild/g1",follow_redirects=True).text).group(1)
        self.assertEqual(self.c.post("/guild/g1/events/edit",data=dict(csrf=csrf,action="save",title="Raid",event_type="raid",start="2099-12-11T20:00",capacity="1")).status_code,302)
        with connect() as db:
            self.eid=json.loads(db.execute("SELECT payload FROM snapshots").fetchone()[0])["events"][0]["id"]
            db.execute("INSERT INTO discord_raid_posts VALUES (?,?,?,?,?,?)",("g1",self.eid,self.server,self.channel,self.message,"1:fixture"))
        self.args=dict(csrf=csrf,event=self.eid,character="main",role="H",revision="1",status="6")
    def guest(self,actor,status,**kw):
        return guest_respond(connect,self.server,self.channel,self.message,actor,status,**kw)
    def test_active_rank_policy_denies_guest_on_existing_board(self):
        with connect() as db:
            db.execute("INSERT INTO rank_permission_revisions VALUES ('g1',1)")
        with self.assertRaises(HTTPException) as ctx:
            self.guest(self.actor,"6",name="Guestfixture",spec="shaman_restoration")
        self.assertEqual(ctx.exception.code,403)
        with connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM discord_guest_signups").fetchone()[0],0)
            db.execute("DELETE FROM rank_permission_revisions WHERE guild_id='g1'")
        self.assertEqual(self.guest(self.actor,"6",name="Guestfixture",spec="shaman_restoration"),"6")
        with connect() as db:
            db.execute("INSERT INTO rank_permission_revisions VALUES ('g1',1)")
        with self.assertRaises(HTTPException) as ctx:
            guest_context(connect,self.server,self.channel,self.message,self.actor)
        self.assertEqual(ctx.exception.code,403)

    def test_guest_lifecycle_and_shared_limit(self):
        self.assertEqual(self.guest(self.actor,"6",name="Guestfixture",spec="shaman_restoration",display_name="PrivateDiscordFixture"),"6")
        self.assertEqual(guest_context(connect,self.server,self.channel,self.message,self.actor)["name"],"Guestfixture")
        self.assertEqual(self.c.post("/guild/g1/events/respond",data=self.args).status_code,302)
        with connect() as db:
            self.assertEqual(db.execute("SELECT status FROM event_signups").fetchone()[0],5)
            self.assertEqual(db.execute("SELECT count(*) FROM users").fetchone()[0],1)
            payload=db.execute("SELECT payload FROM snapshots").fetchone()[0]
            self.assertNotIn(self.actor,payload)
            self.assertNotIn("PrivateDiscordFixture",payload)
        with self.assertRaises(HTTPException):self.guest(self.other,"6",name="Guestfixture",spec="shaman_restoration")
        with self.assertRaises(HTTPException):self.guest(self.other,"6",name="Main",spec="shaman_restoration")
        self.assertEqual(self.guest(self.actor,"remove"),"remove")
        self.assertEqual(self.c.post("/guild/g1/events/respond",data=self.args).status_code,302)
        self.assertEqual(self.guest(self.actor,"6"),"5")
        with connect() as db:self.assertEqual(db.execute("SELECT status FROM event_signups").fetchone()[0],6)
    def test_disabled_and_linked_fail_closed(self):
        with connect() as db:db.execute("INSERT INTO disabled_modules VALUES ('g1','discord')")
        with self.assertRaises(HTTPException):self.guest(self.actor,"6",name="Guestfixture",spec="shaman_restoration")
        with connect() as db:
            db.execute("DELETE FROM disabled_modules WHERE guild_id='g1'")
            db.execute("INSERT INTO discord_account_links VALUES ('fixture-leader',?,'example',0)",(self.actor,))
        with self.assertRaises(HTTPException):self.guest(self.actor,"6",name="Guestfixture",spec="shaman_restoration")
        with connect() as db:self.assertEqual(db.execute("SELECT count(*) FROM discord_guest_signups").fetchone()[0],0)

    def test_guest_plan_publish_and_delete(self):
        import raid_plan
        from raid_signup import guest_cleanup,guest_export
        self.assertEqual(self.guest(self.actor,"6",name="Guestfixture",spec="shaman_restoration"),"6")
        self.assertEqual(self.c.post("/guild/g1/events/respond",data=self.args).status_code,302)
        with connect() as db:
            db.execute("BEGIN IMMEDIATE")
            event=json.loads(db.execute("SELECT payload FROM snapshots").fetchone()[0])["events"][0]
            answers=raid_plan.signups(db,"g1",self.eid)
            guest=next(s for s in answers if s.get("guest"))
            self.assertNotIn(self.actor,guest["user_id"])
            form=dict(revision="0",source=raid_plan.signature(event,answers),confirm="1")
            form["position_"+guest["user_id"]]="1"
            form["position_1"]="0"
            raid_plan.save(db,"g1",event,answers,form,"publish")
            published=raid_plan.published(db,"g1",event)
            self.assertEqual({p["name"]:p["position"] for p in published},{"Guestfixture":1,"Main":0})
            self.assertEqual(len(guest_export(db,self.actor,self.server)["signups"]),1)
            self.assertEqual(len(guest_export(db,self.actor,self.server)["positions"]),2)
            self.assertEqual(guest_export(db,self.other,self.server)["positions"],[])
            self.assertEqual(guest_export(db,self.actor,"923456789012345678")["positions"],[])
            self.assertEqual(guest_export(db,self.other,self.server)["signups"],[])
        page=self.c.get("/guild/g1/events/plan?id="+self.eid,follow_redirects=True)
        self.assertEqual(page.status_code,200)
        self.assertIn("Guestfixture",page.text)
        self.assertNotIn(self.actor,page.text)
        with connect() as db:
            db.execute("BEGIN IMMEDIATE")
            self.assertEqual(guest_cleanup(db,self.actor,self.server)["withdrawn"],1)
            self.assertEqual(db.execute("SELECT count(*) FROM raid_guest_plan_positions").fetchone()[0],0)
            self.assertEqual(db.execute("SELECT count(*) FROM discord_guest_signups").fetchone()[0],0)
            self.assertEqual(db.execute("SELECT count(*) FROM event_signups").fetchone()[0],1)
            event=json.loads(db.execute("SELECT payload FROM snapshots").fetchone()[0])["events"][0]
            self.assertIsNone(raid_plan.published(db,"g1",event))
            self.assertNotIn("Guestfixture",json.dumps(event))
    def test_link_transfer_requires_proven_character(self):
        import time
        from raid_signup import guest_cleanup
        self.assertEqual(self.guest(self.actor,"6",name="Guestfixture",spec="shaman_restoration"),"6")
        with connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("INSERT INTO character_claims VALUES ('g1','guestfixture',1,'Guestfixture')")
            db.execute("INSERT INTO bnet_characters VALUES (1,'eu',100,'guestfixture','Guestfixture',?)",(int(time.time()),))
            db.execute("INSERT INTO bnet_character_classes VALUES (1,'eu',100,'SHAMAN')")
            db.execute("INSERT INTO bnet_claims VALUES ('g1','guestfixture',1,'eu',100)")
            self.assertEqual(guest_cleanup(db,self.actor,uid=1)["adopted"],1)
            self.assertEqual(tuple(db.execute("SELECT user_id,name,status,spec FROM event_signups").fetchone()),(1,"Guestfixture",6,"shaman_restoration"))
            self.assertEqual(db.execute("SELECT count(*) FROM discord_raid_guests").fetchone()[0],0)
    def test_active_policy_rejects_guest_adoption_without_fresh_character(self):
        import time
        from raid_signup import guest_cleanup
        self.assertEqual(self.guest(self.actor,"6",name="Guestfixture",spec="shaman_restoration"),"6")
        with connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("INSERT INTO character_claims VALUES ('g1','guestfixture',1,'Guestfixture')")
            db.execute("INSERT INTO bnet_characters VALUES (1,'eu',100,'guestfixture','Guestfixture',?)",(int(time.time()),))
            db.execute("INSERT INTO bnet_character_classes VALUES (1,'eu',100,'SHAMAN')")
            db.execute("INSERT INTO bnet_claims VALUES ('g1','guestfixture',1,'eu',100)")
            db.execute("INSERT INTO rank_permission_revisions VALUES ('g1',1)")
            result=guest_cleanup(db,self.actor,uid=1)
            self.assertEqual(result["adopted"],0)
            self.assertEqual(result["withdrawn"],1)
            self.assertEqual(db.execute("SELECT count(*) FROM event_signups").fetchone()[0],0)
            self.assertEqual(db.execute("SELECT count(*) FROM discord_guest_signups").fetchone()[0],0)

    def test_link_preserves_existing_verified_signup(self):
        from raid_signup import guest_cleanup
        self.assertEqual(self.guest(self.actor,"6",name="Guestfixture",spec="shaman_restoration"),"6")
        self.assertEqual(self.c.post("/guild/g1/events/respond",data=self.args).status_code,302)
        with connect() as db:
            db.execute("BEGIN IMMEDIATE")
            old=tuple(db.execute("SELECT * FROM event_signups").fetchone())
            self.assertEqual(guest_cleanup(db,self.actor,uid=1)["withdrawn"],1)
            self.assertEqual(tuple(db.execute("SELECT * FROM event_signups").fetchone()),old)
            self.assertEqual(db.execute("SELECT count(*) FROM discord_guest_signups").fetchone()[0],0)

    def test_existing_guest_reply_is_preferred_over_global_default(self):
        self.assertEqual(self.guest(self.actor,"8",name="Guestfixture",spec="shaman_restoration"),"8")
        with connect() as db:
            db.execute("UPDATE discord_raid_guests SET name='Otherfixture',spec='mage_fire' WHERE discord_id=?",(self.actor,))
        context=guest_context(connect,self.server,self.channel,self.message,self.actor)
        self.assertEqual((context["name"],context["spec"],context["status"]),("Guestfixture","shaman_restoration","8"))

    def test_parallel_guest_and_verified_last_slot(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        from raid_signup import respond
        barrier=Barrier(2)
        def guest():
            barrier.wait(timeout=10)
            return self.guest(self.actor,"6",name="Guestfixture",spec="shaman_restoration")
        def registered():
            barrier.wait(timeout=10)
            with connect() as db:
                db.execute("BEGIN IMMEDIATE")
                return respond(db,"g1",self.eid,1,"1","main","H","6")
        with ThreadPoolExecutor(max_workers=2) as pool:
            a=pool.submit(guest);b=pool.submit(registered)
            self.assertEqual(sorted([a.result(timeout=30),b.result(timeout=30)]),["5","6"])

    def test_verified_owner_can_reclaim_guest_reserved_character(self):
        import time
        self.assertEqual(self.guest(self.actor,"6",name="Guestfixture",spec="shaman_restoration"),"6")
        with connect() as db:
            db.execute("INSERT INTO character_claims VALUES ('g1','guestfixture',1,'Guestfixture')")
            db.execute("INSERT INTO bnet_characters VALUES (1,'eu',100,'guestfixture','Guestfixture',?)",(int(time.time()),))
            db.execute("INSERT INTO bnet_character_classes VALUES (1,'eu',100,'SHAMAN')")
            db.execute("INSERT INTO bnet_claims VALUES ('g1','guestfixture',1,'eu',100)")
        args=dict(self.args,character="guestfixture",spec="shaman_restoration")
        self.assertEqual(self.c.post("/guild/g1/events/respond",data=dict(args,spec="mage_fire")).status_code,400)
        with connect() as db:self.assertEqual(db.execute("SELECT count(*) FROM discord_guest_signups").fetchone()[0],1)
        self.assertEqual(self.c.post("/guild/g1/events/respond",data=args).status_code,302)
        with connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM discord_guest_signups").fetchone()[0],0)
            self.assertEqual(tuple(db.execute("SELECT user_id,status FROM event_signups").fetchone()),(1,6))
            self.assertEqual(db.execute("SELECT count(*) FROM discord_raid_guests").fetchone()[0],1)
        with self.assertRaises(HTTPException):self.guest(self.actor,"6",name="Guestfixture",spec="shaman_restoration")
    def test_guest_rejects_wrong_post_and_hidden_event(self):
        for server,channel,message in ((self.other,self.channel,self.message),(self.server,self.other,self.message),(self.server,self.channel,self.other)):
            with self.assertRaises(HTTPException):
                guest_respond(connect,server,channel,message,self.actor,"6",name="Guestfixture",spec="shaman_restoration")
        with connect() as db:db.execute("INSERT INTO hidden_events VALUES (?,?)",("g1",self.eid))
        with self.assertRaises(HTTPException):self.guest(self.actor,"6",name="Guestfixture",spec="shaman_restoration")
        with connect() as db:self.assertEqual(db.execute("SELECT count(*) FROM discord_guest_signups").fetchone()[0],0)

    def test_guest_dialog_replay_and_newer_dialog(self):
        def ticket():
            return guest_context(connect,self.server,self.channel,self.message,self.actor,with_ticket=True)["ticket"]
        first=ticket();second=ticket()
        args=dict(name="Guestfixture",spec="shaman_restoration",revision="1")
        with self.assertRaises(HTTPException):self.guest(self.actor,"6",ticket=first,**args)
        self.assertEqual(self.guest(self.actor,"6",ticket=second,**args),"6")
        with self.assertRaises(HTTPException):self.guest(self.actor,"8",ticket=second,**args)
        stale=ticket()
        self.guest(self.actor,"remove")
        with self.assertRaises(HTTPException):self.guest(self.actor,"6",ticket=stale,**args)
        with connect() as db:self.assertEqual(db.execute("SELECT count(*) FROM discord_guest_signups").fetchone()[0],0)

    def test_guest_ticket_bound_to_actor_and_expiry(self):
        ticket=guest_context(connect,self.server,self.channel,self.message,self.actor,with_ticket=True)["ticket"]
        args=dict(name="Guestfixture",spec="shaman_restoration",revision="1",ticket=ticket)
        with self.assertRaises(HTTPException):self.guest(self.other,"6",**args)
        with connect() as db:db.execute("UPDATE raid_dialog_tickets SET expires=0")
        with self.assertRaises(HTTPException):self.guest(self.actor,"6",**args)

    def test_verified_dialog_rejects_web_change_and_aba(self):
        from raid_signup import discord_choices
        with connect() as db:db.execute("INSERT INTO discord_account_links VALUES ('fixture-leader',?,'example',0)",(self.actor,))
        context=(connect,self.server,self.channel,self.message,self.actor)
        ticket=discord_choices(*context,with_ticket=True)[4]
        self.assertEqual(self.c.post("/guild/g1/events/respond",data=self.args).status_code,302)
        self.assertEqual(self.c.post("/guild/g1/events/respond",data=dict(self.args,status="remove")).status_code,302)
        with self.assertRaises(HTTPException):discord_respond(*context,"6",role="H",key="main",revision="1",ticket=ticket)
        with connect() as db:self.assertEqual(db.execute("SELECT count(*) FROM event_signups").fetchone()[0],0)

    def test_guest_delete_invalidates_unsubmitted_dialog(self):
        from raid_signup import guest_cleanup
        ticket=guest_context(connect,self.server,self.channel,self.message,self.actor,with_ticket=True)["ticket"]
        with connect() as db:
            db.execute("BEGIN IMMEDIATE")
            guest_cleanup(db,self.actor,self.server)
        with self.assertRaises(HTTPException):self.guest(self.actor,"6",name="Guestfixture",spec="shaman_restoration",ticket=ticket)

    def test_unlink_and_relink_invalidates_verified_and_guest_dialogs(self):
        from discord_support import issue_link_code, redeem_link, unlink_account, unlink_discord
        from raid_signup import discord_choices
        context=(connect,self.server,self.channel,self.message,self.actor)
        with connect() as db:
            db.execute("INSERT INTO discord_account_links VALUES ('fixture-leader',?,'example',0)",(self.actor,))
        verified=discord_choices(*context,with_ticket=True)[4]
        with connect() as db:
            db.execute("BEGIN IMMEDIATE")
            self.assertTrue(unlink_account(db,1))
            self.assertEqual(db.execute("SELECT count(*) FROM raid_dialog_tickets").fetchone()[0],0)
        guest=guest_context(*context,with_ticket=True)["ticket"]
        status,code=issue_link_code(connect,self.server,self.actor,"example")
        self.assertEqual(status,"created")
        with connect() as db:
            db.execute("BEGIN IMMEDIATE")
            self.assertEqual(redeem_link(db,1,code),"linked")
        with self.assertRaises(HTTPException):
            discord_respond(*context,"6",role="H",key="main",revision="1",ticket=verified)
        fresh=discord_choices(*context,with_ticket=True)[4]
        self.assertEqual(discord_respond(*context,"6",role="H",key="main",revision="1",ticket=fresh),"6")
        self.assertEqual(unlink_discord(connect,self.server,self.actor),"unlinked")
        with self.assertRaises(HTTPException):
            self.guest(self.actor,"6",name="Guestfixture",spec="shaman_restoration",ticket=guest)
        with connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM discord_guest_signups").fetchone()[0],0)
            self.assertEqual(db.execute("SELECT status FROM event_signups").fetchone()[0],6)
    def test_unlinked_discord_command_invalidates_guest_dialog(self):
        from discord_support import unlink_discord
        ticket=guest_context(connect,self.server,self.channel,self.message,self.actor,with_ticket=True)["ticket"]
        self.assertEqual(unlink_discord(connect,self.server,self.actor),"unlinked")
        with self.assertRaises(HTTPException):
            self.guest(self.actor,"6",name="Guestfixture",spec="shaman_restoration",ticket=ticket)

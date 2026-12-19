import unittest
from discord_support import recipe_question,rank_recipes,snowflake
from characters import group_characters,role_labels

class FeatureTests(unittest.TestCase):
    def test_questions(self):
        self.assertEqual(recipe_question("Wer kann arkanitbarren?"),"arkanitbarren")
        self.assertEqual(recipe_question("Wer stellt Runenstofftasche her?"),"Runenstofftasche")
        self.assertIsNone(recipe_question("Heute Raid?"))
        self.assertEqual(recipe_question("Who can arcanite bar?"),"arcanite bar")
        r=dict(name="Arkanitbarren",english="Arcanite Bar",itemName="Arkanitbarren",itemEnglish="Arcanite Bar",spellId=17187,itemId=12360,crafters=[{"name":"Example"}])
        self.assertEqual(rank_recipes([r],"arkanitbarren"),[r])
        self.assertEqual(rank_recipes([r],"arkanitbaren"),[r])
        self.assertEqual(rank_recipes([r],"12360"),[r])
        self.assertEqual(rank_recipes([r],"not-a-recipe"),[])
        self.assertFalse(snowflake("https://example.com"))
        self.assertTrue(snowflake("123456789012345678"))
    def test_grouping(self):
        people=[dict(name="Main"),dict(name="Twink",main="main"),dict(name="Alt",main="Twink"),dict(name="CycleA",main="CycleB"),dict(name="CycleB",main="CycleA"),dict(name="Unknown",main="Missing")]
        groups=group_characters(people)
        m=next(g for g in groups if g["main"]["name"]=="Main")
        self.assertEqual([x["name"] for x in m["twinks"]],["Alt","Twink"])
        self.assertEqual(sum(1+len(g["twinks"]) for g in groups),len(people))
        self.assertEqual(role_labels("TH"),["Tank","Heiler"])

    def test_raidboard_metadata_and_specialization_icons(self):
        from discord_bot import raid_embed
        e=dict(id="web-example",source="web",revision=1,title="Raid",raidLead="Leader",startTime="2099-12-11T20:00:00",participantsComplete=True,participants=[dict(name="Druid",role="R",status=6,spec="druid_balance",**{"class":"DRUID"})])
        c=dict(guild_id="g1",timezone="Europe/Berlin",participant_names=1)
        icon="<:spec_druid_balance:123456789012345678>"
        result=raid_embed(e,c,{},spec_icons={"druid_balance":icon})
        self.assertIn("Leader",result.description)
        self.assertIn(":D>",result.description)
        self.assertIn(":t>",result.description)
        self.assertIn(":R>",result.description)
        self.assertIn(icon,str(result.to_dict()))
        self.assertIn("Ranged",str(result.to_dict()))
        c["participant_names"]=0
        self.assertNotIn("Druid",str(raid_embed(e,c,{},spec_icons={"druid_balance":icon}).to_dict()))

    def test_discord_main_context_embed_does_not_count_twice(self):
        from discord_bot import raid_embed
        e=dict(id="web-test",source="web",revision=1,title="Raid",startTime="2099-12-11T20:00:00",participantsComplete=True,
               participants=[dict(name="SignedAlt",role="R",status=6,spec="mage_fire",**{"class":"MAGE"},
                                  mainContext=dict(name="VisibleMain",classToken="PALADIN"))])
        c=dict(guild_id="g1",timezone="Europe/Berlin",participant_names=1)
        result=raid_embed(e,c,{})
        self.assertNotIn("VisibleMain",str(result.to_dict()))
        self.assertIn("(Alt)",str(result.to_dict()))
        self.assertIn("SignedAlt",str(result.to_dict()))
        self.assertIn("**1**",result.description)
        self.assertTrue(any("Ranged (1)" in f.name or "Ranged" in f.name and "(1)" in f.name for f in result.fields))
        c["participant_names"]=0
        self.assertNotIn("VisibleMain",str(raid_embed(e,c,{}).to_dict()))
        self.assertNotIn("SignedAlt",str(raid_embed(e,c,{}).to_dict()))
        c["participant_names"]=1
        c["signup_disabled"]=1
        self.assertNotIn("(Alt)",str(raid_embed(e,c,{}).to_dict()))
        self.assertNotIn("VisibleMain",str(raid_embed(e,c,{}).to_dict()))
        self.assertIn("SignedAlt",str(raid_embed(e,c,{}).to_dict()))

    def test_custom_raid_role_emojis(self):
        from discord_visuals import ROLE_EMOJI_IDS, role_icon, component_emoji
        from discord_bot import raid_embed
        self.assertEqual(ROLE_EMOJI_IDS,{"H":898011741735235645,"T":878310168289505301,"R":592446395596931072,"M":734439523328720913})
        icons={key:f"<:role_{key.lower()}:{value}>" for key,value in ROLE_EMOJI_IDS.items()}
        for key,value in ROLE_EMOJI_IDS.items():
            self.assertEqual(component_emoji(role_icon(key,icons)).id,value)
        self.assertEqual(role_icon("H",{}),"💚")
        e=dict(id="web-test",source="web",revision=1,title="Raid",startTime="2099-12-11T20:00:00",participantsComplete=True,participants=[])
        c=dict(guild_id="g1",timezone="Europe/Berlin",participant_names=1)
        result=raid_embed(e,c,{},role_icons=icons)
        for emoji in icons.values():
            self.assertTrue(any(emoji in field.name for field in result.fields))

    def test_spec_options_have_unique_roles(self):
        from characters import SELECTABLE_SPECS, canonical_spec, spec_options
        self.assertTrue(all(s["roles"] in ("T","M","R","H") for s in SELECTABLE_SPECS.values()))
        self.assertEqual(canonical_spec("druid_feral","T"),"druid_feral_t")
        self.assertEqual(canonical_spec("druid_feral","M"),"druid_feral_m")
        self.assertEqual(canonical_spec("druid_feral"),"")
        self.assertIn("druid_feral_t",dict(spec_options("DRUID","T")))
        self.assertNotIn("druid_feral_m",dict(spec_options("DRUID","T")))

    def test_web_raid_groups_respect_status_and_role_visibility(self):
        from characters import web_raid_groups
        event=dict(rolesVisible=True,roleLimits={"T":2},participants=[
            dict(name="Tank",role="T",status=6),dict(name="Bench",role="T",status=5),
            dict(name="Late",role="M",status=9),dict(name="Healer",role="H",status=6)])
        groups={key:(players,limit) for key,label,players,limit in web_raid_groups(event)}
        self.assertEqual([p["name"] for p in groups["T"][0]],["Tank"])
        self.assertEqual(groups["T"][1],2)
        self.assertEqual([p["name"] for p in groups["5"][0]],["Bench"])
        self.assertEqual([p["name"] for p in groups["9"][0]],["Late"])
        self.assertEqual(sum(len(players) for players,limit in groups.values()),4)
        hidden=web_raid_groups(dict(rolesVisible=False,participants=[dict(name="Hidden")]))
        self.assertEqual([g[0] for g in hidden],["other"])

    def test_raid_embed_limits(self):
        # The bot's rendering path is exercised without connecting to Discord.
        from discord_bot import raid_embed
        e=dict(id="1",title="Test",startTime="2099-12-11T20:00:00",participantsComplete=True,participants=[dict(name=f"Character {i} "+"x"*90,status=i%9) for i in range(1000)])
        c=dict(guild_id="g1",timezone="Europe/Berlin",participant_names=1)
        embed=raid_embed(e,c,{})
        self.assertLessEqual(len(embed),6000)
        self.assertTrue(all(len(f.value)<=1024 for f in embed.fields))
        c["participant_names"]=0
        self.assertNotIn("Character",str(raid_embed(e,c,{}).to_dict()))

    def test_discord_class_icons_and_tooltip(self):
        from discord_visuals import class_token, character_name, render_tooltip
        from discord_bot import raid_embed, answer
        icon="<:wow_mage:123456789012345678>"
        self.assertEqual(class_token("Magier"),"MAGE")
        self.assertEqual(class_token("Unknown"),"")
        self.assertEqual(character_name("Aira","MAGE",{"MAGE":icon}),icon+" Aira")
        e=dict(id="1",title="Test",startTime="2099-12-11T20:00:00",participantsComplete=True,participants=[dict(name="Aira",status=1)])
        c=dict(guild_id="g1",timezone="Europe/Berlin",participant_names=1)
        self.assertIn(icon,str(raid_embed(e,c,{},{"aira":"MAGE"},{"MAGE":icon}).to_dict()))
        self.assertIn(icon,answer([dict(name="Test",profession="Tailoring",crafters=[dict(name="Aira")])],{"aira":"MAGE"},{"MAGE":icon}))
        data=dict(name="Krol Blade",quality=4,lines=[dict(t="+10 Stärke",r="",c="g")])
        self.assertTrue(render_tooltip(data).read().startswith(b"\x89PNG"))


    def test_database_health_failure(self):
        import psycopg
        from unittest.mock import patch
        from app import app
        self.assertEqual(app.test_client().get("/health").status_code,200)
        with patch("app.connect",side_effect=psycopg.OperationalError("database unavailable")):
            response=app.test_client().get("/health")
            self.assertEqual(response.status_code,503)
            self.assertEqual(response.json,{"status":"unavailable"})

    def test_database_health_with_real_connection_factory_failure(self):
        import psycopg
        from unittest.mock import patch
        from app import app
        client=app.test_client()
        with client.session_transaction() as session:
            session["sid"]="fixture-session"
        # Patch the shared backend, not just app.connect: the portal captures
        # the original connect function at installation.
        from psycopg_pool import PoolTimeout
        errors = [psycopg.OperationalError("fixture connection lost"), PoolTimeout("fixture pool exhausted")]
        for error in errors:
            with self.subTest(error=type(error).__name__), patch("app._backend.connect",side_effect=error) as connection:
                response=client.get("/health")
                self.assertEqual(response.status_code,503)
                self.assertEqual(response.json,{"status":"unavailable"})
                self.assertEqual(connection.call_count,1)
                self.assertIn("no-store",response.headers["Cache-Control"])
                response=client.get("/")
                self.assertEqual(response.status_code,503)
                self.assertEqual(response.json,{"status":"unavailable"})
        self.assertEqual(client.get("/health").status_code,200)

class DiscordBoardTests(unittest.IsolatedAsyncioTestCase):
    async def test_missing_unchanged_raid_post_recreated(self):
        import discord
        from types import SimpleNamespace
        from unittest.mock import AsyncMock,patch
        from discord_bot import GuildsyncBot,raid_embed
        from discord_support import stable_key
        c=dict(guild_id="g1",approved=1,enabled=1,server_id="123",raid_channel="456",participant_names=0,timezone="Europe/Berlin")
        event=dict(id="e1",title="Test",startTime="2099-12-11T20:00:00",participantsComplete=False)
        old=dict(guild_id="g1",event_id="e1",server_id="123",channel_id="456",message_id="1",fingerprint=stable_key(raid_embed(event,c,{}).to_dict()))
        channel=SimpleNamespace(id=456,fetch_message=AsyncMock(side_effect=discord.NotFound(SimpleNamespace(status=404,reason="Not Found"),"Deleted")),send=AsyncMock(return_value=SimpleNamespace(id=2)))
        bot=SimpleNamespace(channel=AsyncMock(return_value=channel),board_verified={},class_icons={},user=SimpleNamespace(id=99))
        def one(sql,args=()):
            return old if "discord_raid_posts" in sql else None
        with patch("discord_bot.rows",return_value=[old]),patch("discord_bot.one",side_effect=one),patch("discord_bot.current_config",return_value=c),patch("discord_bot.publication_allowed",return_value=True),patch("discord_bot.publication_target",return_value=True),patch("discord_bot.write") as write:
            await GuildsyncBot.sync_board(bot,c,[event])
            channel.send.assert_awaited_once()
            self.assertEqual(write.call_args.args[1][4],"2")

    async def test_board_revocation_after_fetch_prevents_edit_or_send(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock,patch
        from discord_bot import GuildsyncBot
        c=dict(guild_id="g1",approved=1,enabled=1,server_id="123",raid_channel="456",participant_names=0,timezone="Europe/Berlin")
        event=dict(id="web-test",source="web",revision=1,title="Raid",startTime="2099-12-11T20:00:00",participantsComplete=True,participants=[])
        old=dict(guild_id="g1",event_id=event["id"],server_id="123",channel_id="456",message_id="1",fingerprint="stale")
        existing=SimpleNamespace(author=SimpleNamespace(id=99),reactions=[],clear_reactions=AsyncMock(),edit=AsyncMock())
        channel=SimpleNamespace(id=456,fetch_message=AsyncMock(return_value=existing),send=AsyncMock())
        bot=SimpleNamespace(channel=AsyncMock(return_value=channel),board_verified={},class_icons={},role_icons={},spec_icons={},user=SimpleNamespace(id=99))
        def one(sql,args=()):
            return old if "discord_raid_posts" in sql else None
        with patch("discord_bot.rows",return_value=[old]),patch("discord_bot.one",side_effect=one),patch("discord_bot.current_config",return_value=c),patch("discord_bot.publication_allowed",return_value=True),patch("discord_bot.publication_target",return_value=False),patch("discord_bot.write") as write:
            await GuildsyncBot.sync_board(bot,c,[event])
        channel.fetch_message.assert_awaited_once()
        existing.edit.assert_not_awaited()
        channel.send.assert_not_awaited()
        write.assert_not_called()

    async def test_role_emoji_provision_reuses_application_assets(self):
        from discord_visuals import ROLE_EMOJI_IDS, provision_role_icons
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch
        class Emoji:
            def __init__(self,id,name):
                self.id=id; self.name=name
            def __str__(self):
                return f"<:{self.name}:{self.id}>"
        existing=Emoji(ROLE_EMOJI_IDS["H"],"healer")
        saved=Emoji(123456789012345678,"gw_role_t_"+str(ROLE_EMOJI_IDS["T"]))
        bot=SimpleNamespace(fetch_application_emojis=AsyncMock(return_value=[existing,saved]),create_application_emoji=AsyncMock(side_effect=lambda name,image: Emoji(223456789012345678,name)))
        icons={}
        with patch("discord_visuals.fetch_role_icon",return_value=b"fixture") as fetch:
            await provision_role_icons(bot,icons)
            self.assertEqual(fetch.call_count,2)
            self.assertEqual(bot.create_application_emoji.await_count,2)
            self.assertEqual(icons["H"],str(existing))
            self.assertEqual(icons["T"],str(saved))
            await provision_role_icons(bot,icons)
            self.assertEqual(bot.create_application_emoji.await_count,2)

    async def test_buttons_only_cleanup_existing_raid_posts(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock,patch
        from discord_bot import GuildsyncBot,raid_embed,SignupBoard,intents
        from discord_support import stable_key
        self.assertFalse(intents.guild_reactions)
        self.assertNotIn("on_raw_reaction_add",GuildsyncBot.__dict__)
        self.assertNotIn("ensure_signup_reactions",GuildsyncBot.__dict__)
        c=dict(guild_id="g1",approved=1,enabled=1,server_id="123",raid_channel="456",participant_names=0,timezone="Europe/Berlin")
        event=dict(id="web-test",source="web",revision=1,title="Raid",startTime="2099-12-11T20:00:00",participantsComplete=True,participants=[])
        old=dict(guild_id="g1",event_id=event["id"],server_id="123",channel_id="456",message_id="1",fingerprint="1:"+stable_key(raid_embed(event,c,{}).to_dict()))
        existing=SimpleNamespace(author=SimpleNamespace(id=99),reactions=[SimpleNamespace(me=True,emoji="✅")],clear_reactions=AsyncMock(),edit=AsyncMock(),add_reaction=AsyncMock())
        channel=SimpleNamespace(id=456,fetch_message=AsyncMock(return_value=existing),send=AsyncMock(return_value=SimpleNamespace(id=2)))
        bot=SimpleNamespace(channel=AsyncMock(return_value=channel),board_verified={},class_icons={},role_icons={},spec_icons={},user=SimpleNamespace(id=99))
        def one(sql,args=()):
            return old if "discord_raid_posts" in sql else None
        with patch("discord_bot.rows",return_value=[old]),patch("discord_bot.one",side_effect=one),patch("discord_bot.current_config",return_value=c),patch("discord_bot.publication_allowed",return_value=True),patch("discord_bot.publication_target",return_value=True),patch("discord_bot.write"):
            await GuildsyncBot.sync_board(bot,c,[event])
        existing.clear_reactions.assert_awaited_once()
        existing.edit.assert_not_awaited()
        existing.add_reaction.assert_not_awaited()
        channel.send.assert_not_awaited()
        # A new raid post has its existing signup buttons, but no seeded reactions.
        with patch("discord_bot.rows",return_value=[]),patch("discord_bot.one",return_value=None),patch("discord_bot.current_config",return_value=c),patch("discord_bot.publication_allowed",return_value=True),patch("discord_bot.publication_target",return_value=True),patch("discord_bot.write"):
            await GuildsyncBot.sync_board(bot,c,[event])
        channel.send.assert_awaited_once()
        self.assertIsInstance(channel.send.call_args.kwargs["view"],SignupBoard)
        self.assertTrue(channel.send.call_args.kwargs["view"].children)
    
    async def test_reaction_cleanup_fallback_and_ownership(self):
        import discord
        from types import SimpleNamespace
        from unittest.mock import AsyncMock
        from discord_bot import clear_raid_reactions
        user=SimpleNamespace(id=99)
        forbidden=discord.Forbidden(SimpleNamespace(status=403,reason="Forbidden"),"Missing Permissions")
        message=SimpleNamespace(author=SimpleNamespace(id=42),channel=SimpleNamespace(id=456),reactions=[SimpleNamespace(me=True,emoji="✅"),SimpleNamespace(me=False,emoji="❌")],clear_reactions=AsyncMock(side_effect=forbidden),remove_reaction=AsyncMock())
        await clear_raid_reactions(message,user)
        message.clear_reactions.assert_not_awaited()
        message.author=user
        await clear_raid_reactions(message,user)
        message.clear_reactions.assert_awaited_once()
        message.remove_reaction.assert_awaited_once_with("✅",user)

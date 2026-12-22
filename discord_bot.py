"""One bot process; shares the portal's persistent database."""
import asyncio
import datetime as dt
import json
import logging
import os
import time
from zoneinfo import ZoneInfo
import discord
from discord import app_commands
from discord.ext import tasks
from app import connect, STATUS, app
from database import begin_consistent_read, begin_raid_write, execute_many, named_rows, snapshot_record
from werkzeug.exceptions import HTTPException
import raid_signup
import raid_board_updates
from threading import Event
from localization import ui as translate_ui
from discord_support import recipe_question, rank_recipes, stable_key, unlink_discord, link_guild
from discord_support import recipe_actor_allowed
from discord_oauth import bot_settings
import raid_plan
from raid_main_context import attach_main_context
import discord_nickname_sync
import discord_rank_sync
import discord_dm_reminders
from wow_assets import refresh_items
from worker_service import worker_mode
from characters import role_labels, SPECS, SPEC_ICONS, RAID_ROLES, spec_options, canonical_spec
from discord_visuals import (class_token, character_name, class_map_for, provision_icons, loot_embed,
                             provision_role_icons, role_icon, component_emoji)

logging.basicConfig(level=logging.INFO)
log=logging.getLogger("guildsync.discord")
TOKEN=bot_settings(connect)["token"].strip()
from blizzard_config import settings_for, public_origin
BASE=public_origin(settings_for(connect))
READ_CONTENT=os.environ.get("DISCORD_MESSAGE_CONTENT","0")=="1"
MENTIONS=discord.AllowedMentions.none()
intents=discord.Intents.none()
intents.guilds=True
intents.guild_messages=True
intents.message_content=READ_CONTENT

def rows(sql,args=()):
    with connect() as db:
        named_rows(db)
        return [dict(r) for r in db.execute(sql,args).fetchall()]
def one(sql,args=()):
    result=rows(sql,args)
    return result[0] if result else None
def write(sql,args=()):
    with connect() as db: db.execute(sql,args)
def bot_configs(gid=None):
    query = """SELECT d.*,g.name,g.realm,g.timezone,g.approved,
               EXISTS(SELECT 1 FROM disabled_modules m WHERE m.guild_id=g.id AND m.module='loot') AS loot_disabled,
               EXISTS(SELECT 1 FROM disabled_modules m WHERE m.guild_id=g.id AND m.module='signups') AS signup_disabled
               FROM discord_config d JOIN guilds g ON g.id=d.guild_id
               WHERE NOT EXISTS(SELECT 1 FROM disabled_modules m WHERE m.guild_id=g.id AND m.module='discord')"""
    records = rows(query) if gid is None else rows(query+" AND g.id=%s", (gid,))
    prefs=one("SELECT value FROM portal_config WHERE name='site_preferences'")
    language=json.loads(prefs["value"]).get("discord_language","de") if prefs else "de"
    for record in records:
        record["language"]=language if language in ("de","en") else "de"
        if record.pop("loot_disabled"):
            record["loot_news"] = 0
    return records

def configs():
    return bot_configs()
def allowed(c,channel):
    # A configured channel must belong to the administrator-approved Discord server.
    return isinstance(channel,discord.TextChannel) and str(channel.guild.id)==c["server_id"]
def current_config(gid):
    return next(iter(bot_configs(gid)), None)
def active(c):
    return c and c["approved"] and c["enabled"]

def publication_allowed(c,key,*,db=None):
    if not active(c):return False
    import rank_permissions
    if db is None:
        with connect() as conn:
            begin_consistent_read(conn)
            return publication_allowed(c,key,db=conn)
    # Validate binding and enablement in the same snapshot as the policy.
    from discord_support import link_guild
    if link_guild(db,c["server_id"])!=c["guild_id"]:return False
    return rank_permissions.publication_allowed(db,c["guild_id"],key)

def publication_target(c,key,field,event_id=None):
    """Last local check before an external Discord write; no network under DB lock."""
    if not active(c):return False
    with connect() as db:
        begin_consistent_read(db)
        named_rows(db)
        current=db.execute("""SELECT d.*,g.realm,g.name,g.timezone,g.approved,
            EXISTS(SELECT 1 FROM disabled_modules m WHERE m.guild_id=g.id AND m.module='signups') AS signup_disabled,
            EXISTS(SELECT 1 FROM disabled_modules m WHERE m.guild_id=g.id AND m.module='loot') AS loot_disabled
            FROM discord_config d JOIN guilds g ON g.id=d.guild_id WHERE d.guild_id=%s""",(c["guild_id"],)).fetchone()
        if not current or not publication_allowed(current,key,db=db):return False
        if any(current[k]!=c[k] for k in ("server_id",field,"realm","name","timezone")):return False
        if field=="raid_channel" and any(current[k]!=c[k] for k in ("participant_names","signup_disabled")):return False
        if field=="news_channel" and (not current["event_news" if key=="events_read" else "loot_news"] or (key=="loot_read" and current["loot_disabled"])):return False
        if event_id is not None and db.execute("SELECT 1 FROM hidden_events WHERE guild_id=%s AND event_id=%s",(c["guild_id"],event_id)).fetchone():return False
        return True


def events(c):
    gid=c["guild_id"]
    today = dt.datetime.now(ZoneInfo(c["timezone"])).date()
    with connect() as db:
        begin_consistent_read(db)
        if not publication_allowed(c,"events_read",db=db):return []
        row = snapshot_record(db, c["realm"], c["name"])
        hidden = {event_id for event_id, in db.execute("SELECT event_id FROM hidden_events WHERE guild_id=%s", (gid,))}
        data = json.loads(row[0]) if row else {"events": []}
        visible = sorted(
            (event for event in data["events"] if event["id"] not in hidden
             and dt.datetime.fromisoformat(event["startTime"]).date() >= today),
            key=lambda event: event["startTime"],
        )
        if c.get("participant_names") and not c.get("signup_disabled"):
            raid_plan.attach(db, gid, visible)
            attach_main_context(db, gid, visible)
        return visible
def loot(c):
    with connect() as db:
        begin_consistent_read(db)
        if not publication_allowed(c,"loot_read",db=db):return []
        row=db.execute("SELECT payload FROM guild_view_data WHERE guild_id=%s AND module='loot'",(c["guild_id"],)).fetchone()
        return json.loads(row[0]) if row else []
def time_stamp(value,c):
    return int(dt.datetime.fromisoformat(value).replace(tzinfo=ZoneInfo(c["timezone"])).timestamp())
def plain(s,limit=250):
    # Avoid user-provided markdown, mentions and invisible controls.
    s="".join(ch for ch in str(s) if ord(ch)>=32)
    return discord.utils.escape_mentions(discord.utils.escape_markdown(s))[:limit]
def signup_open(e,c):
    return bool(e.get("source")=="web" and e["id"].startswith("web-") and not c.get("signup_disabled") and
        dt.datetime.now(ZoneInfo(c["timezone"])).replace(tzinfo=None) <
        dt.datetime.fromisoformat(e["startTime"])-dt.timedelta(minutes=e.get("signupDeadline",0)))

def raid_embed(e,c,role_map,class_map=None,icons=None,spec_icons=None,role_icons=None):
    class_map=class_map or {}; icons=icons or {}; spec_icons=spec_icons or {}
    t=lambda value:translate_ui(value,c.get("language","de"))
    start=time_stamp(e["startTime"],c)
    url=BASE+"/guild#"+e["id"]
    embed=discord.Embed(title=plain(e["title"],240) or t("Gildenveranstaltung"),url=url,color=0xc6a568)
    ps=e.get("participants",[]) if e.get("participantsComplete") else []
    signed=[p for p in ps if p.get("status") in raid_signup.ATTENDING]
    total=f"{len(signed)}/{e['capacity']}" if e.get("capacity") else str(len(signed))
    desc=discord.utils.escape_mentions(discord.utils.escape_markdown(str(e.get("description",""))[:800]))
    lead=plain(e.get("raidLead") or t("Nicht festgelegt"),100)
    header=f"⚑ **Raidlead:** {lead}　👥 **{total}**\n📅 <t:{start}:D>　🕒 <t:{start}:t>　⏳ <t:{start}:R>"
    if e.get("signupDeadline"):
        deadline=int((dt.datetime.fromisoformat(e["startTime"])-dt.timedelta(minutes=e["signupDeadline"])).replace(tzinfo=ZoneInfo(c["timezone"])).timestamp())
        header+="\n"+t("Anmeldeschluss:")+f" <t:{deadline}:R>"
    embed.description=(desc+"\n\n" if desc else "")+header
    labels={**{key:role_icon(key,role_icons)+" "+t(label) for key,label in RAID_ROLES.items()},"D":t("DPS · offen"),"5":t("🪑 Ersatzbank"),"9":t("🕒 Verspätet"),"8":t("❔ Unsicher"),"2":t("❌ Abwesend"),"other":t("Weitere")}
    groups={key:[] for key in labels}
    for player in ps:
        status=player.get("status")
        role=player.get("role","")
        key=str(status) if status in (5,9,8,2) else role if status in raid_signup.ATTENDING and role in raid_signup.VALID_ROLES else "D" if status in raid_signup.ATTENDING else "other"
        groups[key].append(player)
    limits=e.get("roleLimits",{})
    def lines(people,budget):
        if not c.get("participant_names"):return "–"
        buf=[];size=0
        for player in sorted(people,key=lambda x:(x.get("mainContext",{}).get("name",x["name"]).casefold(),x["name"].casefold())):
            token=class_token(player.get("classToken"),player.get("class"),player.get("className"),class_map.get(player["name"].casefold()))
            spec_key=canonical_spec(player.get("spec",""),player.get("role"))
            spec=SPECS.get(spec_key)
            icon=spec_icons.get(spec_key) or icons.get(token,"")
            name=character_name(player["name"],token,{token:icon} if icon else {},40)
            if spec and spec_key not in spec_icons:name+=" · "+plain(spec["label"],28)
            if not icon and not spec and token:name+=" · "+plain(token,20)
            if player.get("guest"):name+=" ("+t("Discord-Gast")+")"
            main=player.get("mainContext")
            if main and not c.get("signup_disabled"):
                name+=" ("+t("Alt")+")"
            # A context label never counts as a second participant.
            if size+len(name)+1>max(0,budget-40):break
            buf.append(name);size+=len(name)+1
        if len(buf)<len(people):buf.append(f"… +{len(people)-len(buf)} "+t("weitere · Webansicht"))
        return "\n".join(buf) or "–"
    if e.get("participantsComplete"):
        for key in ("T","M","R","H","D","5","9","8","2","other"):
            people=groups[key]
            if key not in raid_signup.ROLES and not people:continue
            count=str(len(people))
            if key in raid_signup.VALID_ROLES and limits.get(key):count+=f"/{limits[key]}"
            field=f"{labels[key]} ({count})"
            value=lines(people,max(0,min(850,5100-len(embed))))
            embed.add_field(name=field,value=value,inline=key in raid_signup.VALID_ROLES)
    else:
        embed.add_field(name=t("Teilnehmer"),value=t("Teilnehmerliste nicht verfügbar."),inline=False)
    if c.get("participant_names") and not c.get("signup_disabled") and "publishedPlan" in e:
        planned=[]
        budget=max(0,min(1000,5650-len(embed)))
        for p in e["publishedPlan"]:
            slot=str(p["position"]) if p["position"] else t("Ersatzbank")
            spec=SPECS.get(p.get("spec"),{}).get("label","")
            line=f"{slot} · {plain(p['name'],40)} · {t(RAID_ROLES.get(p['role'],'DPS'))}"+(" · "+plain(spec,30) if spec else "")
            if len("\n".join(planned+[line]))>budget-40:break
            planned.append(line)
        if len(planned)<len(e["publishedPlan"]):planned.append(t("Weitere Plätze in Guildwatch"))
        if budget>=80:embed.add_field(name=t("Veröffentlichte Aufstellung"),value="\n".join(planned) or "–",inline=False)
    embed.add_field(name="Web View",value=f"[{t('Termin in Guildwatch')}]({url})",inline=False)
    embed.set_footer(text=t("Guildwatch · Anmeldung offen") if signup_open(e,c) else t("Guildwatch · Anmeldung geschlossen / Nur Ansicht"))
    return embed
def lookup(c,query):
    from battlenet import cached_roster
    from armory_v2 import cached_guild_professions, search_guild_recipes
    with connect() as db:
        roster = cached_roster(db,c["guild_id"])
    profiles = cached_guild_professions(connect,c["realm"],roster)
    return rank_recipes(search_guild_recipes(profiles,q=query),query)

def answer(matches,class_map=None,icons=None,language="de"):
    class_map=class_map or {}
    icons=icons or {}
    t=lambda value:translate_ui(value,language)
    if not matches:return t("Kein passendes Rezept in den synchronisierten Gildendaten gefunden.")
    lines=[]
    footer="\n\n*"+t("Gespeicherte Daten – keine Live-Verfügbarkeit.")+"*"
    for r in matches:
        people=r["crafters"]
        header="**"+plain(r["name"],100)+"** ("+plain(r["profession"],60)+")\n"
        budget=1900-len(footer)-len("\n\n".join(lines))-len(header)-2
        names=[]
        for p in people[:12]:
            token=class_token(p.get("classToken"),class_map.get(p["name"].casefold()))
            name=character_name(p["name"],token,icons,60)
            if len(", ".join(names+[name]))+20>budget:break
            names.append(name)
        if not names and people:break
        omitted=len(people)-len(names)
        lines.append(header+", ".join(names)+(f" (+{omitted})" if omitted else ""))
    return "\n\n".join(lines)+footer

def interaction_language(interaction):
    return "de" if str(getattr(interaction,"locale","de")).lower().startswith("de") else "en"

def signup_message(status, language="de"):
    return translate_ui("Antwort zurückgezogen.",language) if status=="remove" else translate_ui("Gespeichert:",language)+" "+translate_ui(STATUS[int(status)],language)

class SignupNoteModal(discord.ui.Modal):
    def __init__(self,selection):
        super().__init__(title="Anmeldenotiz")
        self.selection=selection
        self.note=discord.ui.TextInput(label="Nur für dich und die Raidleitung",required=False,max_length=160,default=selection.note)
        self.add_item(self.note)

    async def on_submit(self,interaction):
        if not await self.selection.interaction_check(interaction) or self.selection.is_finished():
            await interaction.response.send_message("Nicht erlaubt.",ephemeral=True);return
        self.selection.note=str(self.note.value)
        await interaction.response.send_message("Notiz übernommen. Speichere anschließend die Antwort.",ephemeral=True)

class SignupSelection(discord.ui.View):
    def __init__(self,actor,context,revision,people,old,classes,icons,spec_icons=None,initial_role=None,initial_status=None,role_icons=None,ticket=None,private=False):
        super().__init__(timeout=180)
        self.private=private
        self.actor=actor;self.context=context;self.revision=revision;self.ticket=ticket
        self.key=None;self.role_filter=initial_role;self.status=initial_status or (str(old["status"]) if old and str(old["status"]) in raid_signup.STATUSES else "6")
        self.spec=canonical_spec(old.get("spec",""),old["role"]) if old else ""
        self.note=old.get("note","") if old else ""
        self.spec_icons=spec_icons or {}
        self.class_icons=icons
        preferred=old["character_key"] if old else next((p["character_key"] for p in people if p["main"]),None)
        self.people=people[:25]
        if preferred in [p["character_key"] for p in self.people]:self.key=preferred
        elif len(self.people)==1:self.key=self.people[0]["character_key"]
        options=[]
        for idx,p in enumerate(self.people):
            token=p.get("class_token") or classes.get(p["name"].casefold(),"")
            emoji=discord.PartialEmoji.from_str(icons[token]) if token in icons else None
            options.append(discord.SelectOption(label=p["name"][:100],value=str(idx),emoji=emoji,description="Main" if p["main"] else "Charakter",default=p["character_key"]==self.key))
        character=discord.ui.Select(placeholder="Charakter auswählen",options=options,row=0)
        async def set_character(interaction):
            self.key=self.people[int(character.values[0])]["character_key"]
            self.spec=""
            self.refresh_specs()
            for option in character.options:option.default=option.value==character.values[0]
            await interaction.response.edit_message(view=self)
        character.callback=set_character;self.add_item(character)
        status=discord.ui.Select(placeholder="Teilnahmestatus",row=2,options=[discord.SelectOption(label=STATUS[int(s)],value=s,default=self.status==s) for s in ("6","8","2","5","9")])
        async def set_status(interaction):
            self.status=status.values[0];await interaction.response.defer()
        status.callback=set_status;self.add_item(status)
        self.spec_select=discord.ui.Select(placeholder="Specc wählen",row=1,options=[discord.SelectOption(label="Nicht festgelegt",value="-")])
        async def set_spec(interaction):
            self.spec="" if self.spec_select.values[0]=="-" else self.spec_select.values[0]
            for option in self.spec_select.options:option.default=option.value==(self.spec or "-")
            await interaction.response.defer()
        self.spec_select.callback=set_spec;self.add_item(self.spec_select);self.refresh_specs()
        if private and old:
            remove=discord.ui.Button(label="Zurückziehen",style=discord.ButtonStyle.secondary,row=4)
            remove.callback=self.private_remove;self.add_item(remove)
    async def private_remove(self,interaction):
        await interaction.response.defer(ephemeral=True)
        try:
            result=await asyncio.to_thread(raid_signup.private_discord_respond,connect,*self.context,"remove",
                revision=self.revision,limit=app.config["GUILD_STORAGE_LIMIT"],ticket=self.ticket)
            await interaction.edit_original_response(content=signup_message(result,interaction_language(interaction)),view=None)
            self.stop()
        except HTTPException as exc:
            await interaction.followup.send(translate_ui(exc.description,interaction_language(interaction)),ephemeral=True)
    def refresh_specs(self):
        person=next((p for p in self.people if p["character_key"]==self.key),{})
        options=spec_options(person.get("class_token",""),self.role_filter)
        if self.spec not in {k for k,s in options}:self.spec=""
        if not self.spec:
            valid={k for k,s in options}
            self.spec=next((p for p in (person.get("main_spec"),person.get("off_spec")) if p in valid),"")
        if not self.spec and len(options)==1:self.spec=options[0][0]
        self.spec_select.options=[discord.SelectOption(label="Nicht festgelegt",value="-",default=not self.spec)]+[discord.SelectOption(label=s["label"],value=k,description=RAID_ROLES[s["roles"]],default=self.spec==k,emoji=component_emoji(self.spec_icons[k]) if self.spec_icons.get(k) else component_emoji(self.class_icons[s["class_token"]]) if s["class_token"] in self.class_icons else None) for k,s in options]
        self.spec_select.placeholder="Specc wählen" if options else "Keine passenden Speccs verfügbar"
    async def interaction_check(self,interaction):
        return interaction.user.id==self.actor and (not self.private or str(interaction.guild_id)==self.context[0])
    @discord.ui.button(label="Notiz",style=discord.ButtonStyle.secondary,row=3)
    async def edit_note(self,interaction,button):
        if self.status not in ("8","9"):
            await interaction.response.send_message("Notizen sind bei Verspätet oder Unsicher möglich.",ephemeral=True);return
        await interaction.response.send_modal(SignupNoteModal(self))

    @discord.ui.button(label="Antwort speichern",style=discord.ButtonStyle.success,row=4)
    async def submit(self,interaction,button):
        if not self.key:
            await interaction.response.send_message(translate_ui("Bitte zuerst einen Charakter wählen.",interaction_language(interaction)),ephemeral=True);return
        if int(self.status) in raid_signup.ATTENDING and not self.spec:
            await interaction.response.send_message(translate_ui("Bitte zuerst einen Specc wählen. Die Rolle wird automatisch gesetzt.",interaction_language(interaction)),ephemeral=True);return
        await interaction.response.defer(ephemeral=True)
        try:
            handler=raid_signup.private_discord_respond if self.private else raid_signup.discord_respond
            result=await asyncio.to_thread(handler,connect,*self.context,self.status,None,self.key,self.revision,app.config["GUILD_STORAGE_LIMIT"],spec=self.spec or None,ticket=self.ticket,note=self.note)
            await interaction.edit_original_response(content=signup_message(result,interaction_language(interaction)),view=None)
            self.stop()
        except HTTPException as exc:
            await interaction.followup.send(translate_ui(exc.description,interaction_language(interaction)),ephemeral=True)

class PrivateRaidBoard(discord.ui.View):
    """Ephemeral event picker. Never attach it to a shared message."""
    def __init__(self,bot,server,actor,gid,events):
        super().__init__(timeout=180)
        self.server,self.actor,self.gid=server,actor,gid
        self.bot=bot
        self.events=events
        picker=discord.ui.Select(placeholder="Raid zur Anmeldung auswählen",options=[
            discord.SelectOption(label=plain(e["title"],100) or "Raid",value=str(i))
            for i,e in enumerate(events)])
        picker.callback=self.choose;self.picker=picker;self.add_item(picker)

    async def interaction_check(self,interaction):
        return str(interaction.guild_id)==self.server and interaction.user.id==self.actor

    async def choose(self,interaction):
        await interaction.response.defer(ephemeral=True,thinking=True)
        try:
            event=self.events[int(self.picker.values[0])]
            context=(self.server,str(self.actor),self.gid,event["id"])
            people,old,ticket=await asyncio.to_thread(raid_signup.private_discord_choices,connect,*context,event["revision"])
            view=SignupSelection(self.actor,context,event["revision"],people,old,{},self.bot.class_icons,
                self.bot.spec_icons,role_icons=self.bot.role_icons,ticket=ticket,private=True)
            await interaction.followup.send(plain(event["title"],160)+" · Charakter, Specc und Status auswählen.",
                view=view,ephemeral=True,allowed_mentions=MENTIONS)
            self.stop()
        except (ValueError,IndexError):
            await interaction.followup.send("Ungültige Auswahl.",ephemeral=True)
        except HTTPException as exc:
            await interaction.followup.send(translate_ui(exc.description,interaction_language(interaction)),ephemeral=True)


class GuestSpecSelection(discord.ui.View):
    def __init__(self,actor,context,revision,status,name,preferred,role,icons,spec_icons,ticket):
        super().__init__(timeout=180)
        self.actor,self.context,self.revision,self.status,self.name=actor,context,revision,status,name
        self.role,self.icons,self.spec_icons=role,icons,spec_icons
        self.ticket=ticket
        self.spec=preferred if preferred in SPECS and (not role or SPECS[preferred]["roles"]==role) else ""
        self.token=SPECS[self.spec]["class_token"] if self.spec else ""
        tokens=sorted({s["class_token"] for s in SPECS.values() if not role or role in s["roles"]})
        self.classes=discord.ui.Select(placeholder="Klasse wählen",row=0,options=[discord.SelectOption(label=t.title(),value=t,default=t==self.token,emoji=component_emoji(icons[t]) if icons.get(t) else None) for t in tokens])
        self.classes.callback=self.set_class;self.add_item(self.classes)
        self.specs=discord.ui.Select(placeholder="Specc wählen",row=1,options=[discord.SelectOption(label="Zuerst Klasse wählen",value="-")])
        self.specs.callback=self.set_spec;self.add_item(self.specs);self.refresh()
    def refresh(self):
        opts=spec_options(self.token,self.role)
        if self.spec not in {k for k,s in opts}:self.spec=""
        self.specs.options=[discord.SelectOption(label=s["label"],value=k,description=RAID_ROLES[s["roles"]],default=k==self.spec,emoji=component_emoji(self.spec_icons[k]) if self.spec_icons.get(k) else None) for k,s in opts] or [discord.SelectOption(label="Zuerst Klasse wählen",value="-")]
        self.specs.disabled=not opts
    async def interaction_check(self,interaction):return interaction.user.id==self.actor
    async def set_class(self,interaction):
        self.token=self.classes.values[0];self.spec=""
        for option in self.classes.options:option.default=option.value==self.token
        self.refresh()
        await interaction.response.edit_message(view=self)
    async def set_spec(self,interaction):
        self.spec=self.specs.values[0]
        for option in self.specs.options:option.default=option.value==self.spec
        await interaction.response.edit_message(view=self)
    @discord.ui.button(label="Anmeldung speichern",style=discord.ButtonStyle.success,row=2)
    async def submit(self,interaction,button):
        if not self.spec or self.spec=="-":
            await interaction.response.send_message("Bitte zuerst einen Specc auswählen.",ephemeral=True);return
        await interaction.response.defer(ephemeral=True)
        try:
            result=await asyncio.to_thread(raid_signup.guest_respond,connect,*self.context,self.status,revision=self.revision,name=self.name,spec=self.spec,display_name=interaction.user.display_name,limit=app.config["GUILD_STORAGE_LIMIT"],ticket=self.ticket)
            await interaction.edit_original_response(content=signup_message(result,interaction_language(interaction)),view=None)
            self.stop()
        except HTTPException as exc:
            await interaction.followup.send(translate_ui(exc.description,interaction_language(interaction)),ephemeral=True)

class GuestSignupModal(discord.ui.Modal):
    def __init__(self,actor,context,revision,status,defaults,role,icons,spec_icons):
        super().__init__(title="Discord-Gastanmeldung")
        self.actor,self.context,self.revision,self.status=actor,context,revision,status
        self.defaults,self.role,self.icons,self.spec_icons=defaults,role,icons,spec_icons
        self.character=discord.ui.TextInput(label="Charaktername (unverifiziert)",max_length=24,default=defaults["name"])
        self.add_item(self.character)
    async def on_submit(self,interaction):
        if interaction.user.id!=self.actor:
            await interaction.response.send_message("Nicht erlaubt.",ephemeral=True);return
        view=GuestSpecSelection(self.actor,self.context,self.revision,self.status,str(self.character.value),self.defaults["spec"],self.role,self.icons,self.spec_icons,self.defaults["ticket"])
        await interaction.response.send_message("Klasse und Specc auswählen. Deine Angaben bleiben unverifiziert; dein Discord-Anzeigename ist für die Raidleitung sichtbar. Der Charakter wird als Standard gespeichert.",view=view,ephemeral=True)

class SignupBoard(discord.ui.View):
    def __init__(self,bot):
        super().__init__(timeout=None);self.bot=bot
        for idx,(label,emoji,status,role) in enumerate((
            ("Tank","🛡️","6","T"),("Melee","⚔️","6","M"),("Ranged","🏹","6","R"),("Heiler","💚","6","H"),
            ("Bench","🪑","5",None),("Late","🕒","9",None),("Tentative","❔","8",None),("Absence","❌","2",None))):
            button=discord.ui.Button(label=label,emoji=component_emoji(role_icon(role,getattr(bot,"role_icons",{}))) if role else emoji,style=discord.ButtonStyle.primary if idx<4 else discord.ButtonStyle.secondary,custom_id="gw:raid:quick:"+label.lower(),row=0 if idx<4 else 1)
            async def click(interaction, status=status, role=role):
                await self.quick(interaction,status,role)
            button.callback=click;self.add_item(button)
    async def quick(self,interaction,status,role):
        if not interaction.guild_id or not interaction.message:return
        context=tuple(map(str,(interaction.guild_id,interaction.channel_id,interaction.message.id,interaction.user.id)))
        try:
            guest=await asyncio.to_thread(raid_signup.guest_context,connect,*context,with_ticket=True)
            if guest is not None:
                await interaction.response.send_modal(GuestSignupModal(interaction.user.id,context,guest["revision"],status,guest,role,self.bot.class_icons,self.bot.spec_icons));return
        except HTTPException as exc:
            await interaction.response.send_message(translate_ui(exc.description,interaction_language(interaction)),ephemeral=True);return
        await interaction.response.defer(ephemeral=True,thinking=True)
        try:
            gid,revision,people,old,ticket=await asyncio.to_thread(raid_signup.discord_choices,connect,*context,with_ticket=True)
            if not people:
                await interaction.followup.send(translate_ui("Keine verifizierten Gildencharaktere.",interaction_language(interaction))+" "+BASE+"/settings/my-characters",ephemeral=True);return
            if role is None and old and status not in ("8","9") and (int(status) not in raid_signup.ATTENDING or old.get("spec")):
                result=await asyncio.to_thread(raid_signup.discord_respond,connect,*context,status,revision=revision,limit=app.config["GUILD_STORAGE_LIMIT"],ticket=ticket)
                await interaction.followup.send(signup_message(result,interaction_language(interaction)),ephemeral=True);return
            classes=await asyncio.to_thread(class_map_for,one,{"guild_id":gid})
            view=SignupSelection(interaction.user.id,context,revision,people,old,classes,self.bot.class_icons,self.bot.spec_icons,initial_role=role,initial_status=status,role_icons=self.bot.role_icons,ticket=ticket)
            await interaction.followup.send(translate_ui("Charakter und Specc auswählen, dann speichern.",interaction_language(interaction)),view=view,ephemeral=True)
        except HTTPException as exc:
            await interaction.followup.send(translate_ui(exc.description,interaction_language(interaction)),ephemeral=True)
    @discord.ui.button(label="Specc",emoji="⚙️",style=discord.ButtonStyle.secondary,custom_id="gw:raid:choose",row=1)
    async def choose(self,interaction,button):
        if not interaction.guild_id or not interaction.message:return
        context=tuple(map(str,(interaction.guild_id,interaction.channel_id,interaction.message.id,interaction.user.id)))
        try:
            guest=await asyncio.to_thread(raid_signup.guest_context,connect,*context,with_ticket=True)
            if guest is not None:
                if guest["status"] not in raid_signup.STATUSES or guest["status"]=="remove":
                    await interaction.response.send_message("Wähle zuerst einen Statusbutton für die Gastanmeldung.",ephemeral=True);return
                await interaction.response.send_modal(GuestSignupModal(interaction.user.id,context,guest["revision"],guest["status"],guest,None,self.bot.class_icons,self.bot.spec_icons));return
        except HTTPException as exc:
            await interaction.response.send_message(translate_ui(exc.description,interaction_language(interaction)),ephemeral=True);return
        await interaction.response.defer(ephemeral=True,thinking=True)
        try:
            gid,revision,people,old,ticket=await asyncio.to_thread(raid_signup.discord_choices,connect,*context,with_ticket=True)
            if not people:
                await interaction.followup.send(translate_ui("Keine verifizierten Gildencharaktere.",interaction_language(interaction))+" "+BASE+"/settings/my-characters",ephemeral=True);return
            classes=await asyncio.to_thread(class_map_for,one,{"guild_id":gid})
            view=SignupSelection(interaction.user.id,context,revision,people,old,classes,self.bot.class_icons,self.bot.spec_icons,role_icons=self.bot.role_icons,ticket=ticket)
            await interaction.followup.send(translate_ui("Wähle Charakter, Specc und Status. Die Rolle wird automatisch gesetzt.",interaction_language(interaction))+(" "+translate_ui("Weitere Charaktere findest du auf der Website.",interaction_language(interaction)) if len(people)>25 else ""),view=view,ephemeral=True)
        except HTTPException as exc:
            await interaction.followup.send(translate_ui(exc.description,interaction_language(interaction)),ephemeral=True)
    @discord.ui.button(label="Zurückziehen",emoji="↩️",style=discord.ButtonStyle.secondary,custom_id="gw:raid:remove",row=2)
    async def remove(self,interaction,button):
        if not interaction.guild_id or not interaction.message:return
        await interaction.response.defer(ephemeral=True,thinking=True)
        try:
            context=tuple(map(str,(interaction.guild_id,interaction.channel_id,interaction.message.id,interaction.user.id)))
            guest=await asyncio.to_thread(raid_signup.guest_context,connect,*context)
            handler=raid_signup.guest_respond if guest is not None else raid_signup.discord_respond
            result=await asyncio.to_thread(handler,connect,*context,"remove")
            await interaction.followup.send(signup_message(result,interaction_language(interaction)),ephemeral=True)
        except HTTPException as exc:
            await interaction.followup.send(translate_ui(exc.description,interaction_language(interaction)),ephemeral=True)

async def clear_raid_reactions(message,bot_user):
    """Clean up former signup reactions, without changing any stored responses."""
    if message.author.id!=bot_user.id or not message.reactions:
        return
    try:
        await message.clear_reactions()
    except discord.Forbidden:
        # Without Manage Messages we can still remove our own seeded reactions.
        for reaction in message.reactions:
            if reaction.me:
                try:await message.remove_reaction(reaction.emoji,bot_user)
                except discord.HTTPException:pass
        log.warning("Cannot clear all raid reactions in channel %s; grant Manage Messages",message.channel.id)
    except discord.HTTPException:
        log.warning("Could not clear raid reactions; will retry during board reconciliation")

class GuildsyncBot(discord.Client):
    def __init__(self):
        super().__init__(intents=intents,allowed_mentions=MENTIONS)
        self.tree=app_commands.CommandTree(self)
        self.cooldowns={}
        self.class_icons={}
        self.spec_icons={}
        self.role_icons={}
        self.board_verified={}
        self.board_lock=asyncio.Lock()
        self.board_wakeups=raid_board_updates.Wakeups()
        self.board_listener_stop=Event()
        self.board_listener_task=None
        self.board_update_task=None
        self.lookup_lock=asyncio.Lock()
        self.lookup_pending=0
        self.guild_lookup_budget={}
        self.news_cursor={}
        @self.tree.command(name="rezept",description="Handwerker für ein WoW-Rezept suchen")
        @app_commands.describe(suche="Rezeptname, Gegenstand oder ID")
        async def recipe(interaction:discord.Interaction,suche:str):
            c=self.recipe_config(interaction.guild_id,interaction.channel_id)
            if not c:
                await interaction.response.send_message(translate_ui("Rezeptabfrage ist in diesem Kanal nicht aktiviert.",interaction_language(interaction)),ephemeral=True);return
            if len(suche)>160:
                await interaction.response.send_message(translate_ui("Bitte kürzere Suchanfrage verwenden.",interaction_language(interaction)),ephemeral=True);return
            if not self.permit_lookup(interaction.user.id):
                await interaction.response.send_message(translate_ui("Bitte kurz warten, bevor du erneut suchst.",interaction_language(interaction)),ephemeral=True);return
            await interaction.response.defer(ephemeral=True,thinking=True)
            result=await self.search(c,suche,interaction.user.id)
            await interaction.followup.send(result,ephemeral=True,allowed_mentions=MENTIONS)
        @self.tree.command(name="guildwatch-raids",description="Deine sichtbaren Gildentermine privat anzeigen")
        @app_commands.guild_only()
        async def private_raids(interaction:discord.Interaction):
            if not interaction.guild_id or interaction.user.bot:return
            await interaction.response.defer(ephemeral=True,thinking=True)
            from discord_support import private_raid_board
            def load():
                with connect() as db:
                    begin_consistent_read(db)
                    return private_raid_board(db,str(interaction.guild_id),str(interaction.user.id),int(time.time()))
            board=await asyncio.to_thread(load)
            view=None
            if board is None:
                message="Kein Zugriff. Prüfe deine Kontoverknüpfung und Gildenberechtigungen."
            elif not board[1]:
                message="Keine anstehenden Gildentermine."
            else:
                gid,agenda=board
                message="\n".join(f"<t:{e['start']}:f> · {plain(e['title'],160)}" for e in agenda)
                message=message[:1700]+"\n"+BASE+"/guild"
                eligible=[e for e in agenda if e["can_signup"]]
                if eligible:view=PrivateRaidBoard(self,str(interaction.guild_id),interaction.user.id,gid,eligible)
            if view is None:
                await interaction.followup.send(message,ephemeral=True,allowed_mentions=MENTIONS)
            else:
                await interaction.followup.send(message,view=view,ephemeral=True,allowed_mentions=MENTIONS)

        @self.tree.command(name="guildwatch-verknuepfen",description="Discord mit deinem Guildwatch-Konto verknüpfen")
        @app_commands.guild_only()
        async def link(interaction:discord.Interaction):
            if not interaction.guild_id or interaction.user.bot:
                await interaction.response.send_message(translate_ui("Nur auf einem verbundenen Gildenserver verfügbar.",interaction_language(interaction)),ephemeral=True);return
            await interaction.response.defer(ephemeral=True,thinking=True)
            with connect() as db:
                available=link_guild(db,str(interaction.guild_id))
            language=interaction_language(interaction)
            message=(translate_ui("Verbinde dein Discord-Konto sicher über OAuth2:",language)+" "+BASE+"/settings/account#discord-account" if available else translate_ui("Guildwatch ist auf diesem Discord-Server nicht aktiv.",language))
            await interaction.followup.send(message,ephemeral=True,allowed_mentions=MENTIONS)

        @self.tree.command(name="guildwatch-trennen",description="Deine Guildwatch-Kontoverknüpfung entfernen")
        @app_commands.guild_only()
        async def unlink(interaction:discord.Interaction):
            if not interaction.guild_id or interaction.user.bot:
                await interaction.response.send_message(translate_ui("Nur auf einem verbundenen Gildenserver verfügbar.",interaction_language(interaction)),ephemeral=True);return
            await interaction.response.defer(ephemeral=True,thinking=True)
            status=await asyncio.to_thread(unlink_discord,connect,str(interaction.guild_id),str(interaction.user.id))
            message=translate_ui("Discord-Verknüpfung und offene Codes entfernt." if status=="unlinked" else "Guildwatch ist auf diesem Discord-Server nicht aktiv.",interaction_language(interaction))
            await interaction.followup.send(message,ephemeral=True,allowed_mentions=MENTIONS)
        @self.tree.command(name="guildwatch-gast-export",description="Eigene Gastanmeldungen dieses Servers exportieren")
        @app_commands.guild_only()
        async def guest_export_command(interaction:discord.Interaction):
            import io
            if not interaction.guild_id or interaction.user.bot:return
            await interaction.response.defer(ephemeral=True,thinking=True)
            with connect() as db:
                data=raid_signup.guest_export(db,str(interaction.user.id),str(interaction.guild_id))
            payload=json.dumps(data,ensure_ascii=False,indent=2).encode()
            if len(payload)>7*1024*1024:
                await interaction.followup.send("Export zu groß. Bitte Betreiber kontaktieren.",ephemeral=True);return
            attachment=discord.File(io.BytesIO(payload),filename="guildwatch-gastdaten.json")
            await interaction.followup.send("Deine Gastdaten dieses Servers.",file=attachment,ephemeral=True,allowed_mentions=MENTIONS)

        @self.tree.command(name="guildwatch-gast-loeschen",description="Eigene Gastdaten dieses Servers löschen")
        @app_commands.guild_only()
        async def guest_delete_command(interaction:discord.Interaction,bestaetigung:str):
            if not interaction.guild_id or interaction.user.bot:return
            if bestaetigung!="DELETE":
                await interaction.response.send_message("Zur Bestätigung DELETE eingeben.",ephemeral=True);return
            await interaction.response.defer(ephemeral=True,thinking=True)
            with connect() as db:
                begin_raid_write(db)
                result=raid_signup.guest_cleanup(db,str(interaction.user.id),str(interaction.guild_id),limit=app.config["GUILD_STORAGE_LIMIT"])
            await interaction.followup.send(f"Gastdaten gelöscht. Antworten entfernt: {result['withdrawn']}. Bereits versandte Discord-Nachrichten und Backups können bestehen bleiben.",ephemeral=True,allowed_mentions=MENTIONS)

    async def setup_hook(self):
        self.add_view(SignupBoard(self))
        try:await self.tree.sync()
        except discord.HTTPException as exc:log.warning("Could not register slash command (HTTP %s)",exc.status)
        self.sync_loop.start()
        loop=asyncio.get_running_loop()
        self.board_listener_task=asyncio.create_task(asyncio.to_thread(
            raid_board_updates.listen,raid_board_updates.connection,self.board_listener_stop,
            lambda key:loop.call_soon_threadsafe(self.board_wakeups.add,key)))
        self.board_update_task=asyncio.create_task(self.run_board_updates())
        self.class_icon_loop.start()
        self.nickname_sync_loop.start()
        self.rank_sync_loop.start()
        self.dm_reminder_loop.start()
    @tasks.loop(minutes=5)
    async def class_icon_loop(self):
        await provision_role_icons(self,self.role_icons)
        await provision_icons(self,self.class_icons)
        await provision_icons(self,self.spec_icons,SPEC_ICONS,prefix="spec_")
    @class_icon_loop.before_loop
    async def before_class_icons(self):
        await self.wait_until_ready()
    @tasks.loop(minutes=1)
    async def dm_reminder_loop(self):
        try:await discord_dm_reminders.run(self,connect,BASE)
        except Exception as exc:log.warning("Discord personal reminders failed (%s)",type(exc).__name__)
    @dm_reminder_loop.before_loop
    async def before_dm_reminders(self):
        await self.wait_until_ready()
    @tasks.loop(minutes=1)
    async def rank_sync_loop(self):
        try:await discord_rank_sync.run(self,connect)
        except Exception as exc:log.warning("Discord rank synchronization failed (%s)",type(exc).__name__)
    @rank_sync_loop.before_loop
    async def before_rank_sync(self):
        await self.wait_until_ready()
    @tasks.loop(minutes=2)
    async def nickname_sync_loop(self):
        try:await discord_nickname_sync.run(self,connect)
        except Exception as exc:log.warning("Discord nickname synchronization failed (%s)",type(exc).__name__)
    @nickname_sync_loop.before_loop
    async def before_nickname_sync(self):
        await self.wait_until_ready()
    async def on_ready(self):
        log.info("Guildwatch Discord bot connected as %s (ID %s)",self.user,self.user.id)
    def recipe_config(self,guild_id,channel_id):
        if not guild_id or not channel_id:return None
        return next((c for c in configs() if active(c) and c["server_id"]==str(guild_id) and c["recipe_channel"]==str(channel_id)),None)
    def permit_lookup(self,user):
        now=time.monotonic()
        self.cooldowns={k:v for k,v in self.cooldowns.items() if now-v<60}
        if user in self.cooldowns and now-self.cooldowns[user]<8:return False
        self.cooldowns[user]=now;return True
    def recipe_actor_allowed(self,c,actor):
        with connect() as db:
            begin_consistent_read(db)
            return recipe_actor_allowed(db,c["guild_id"],c["server_id"],c["recipe_channel"],str(actor))

    async def search(self,c,query,actor=None):
        if actor is None or not self.recipe_actor_allowed(c,actor):
            return translate_ui("Discord-Integration oder Gildenzugang nicht verfügbar.",c.get("language","de"))
        now=time.monotonic();gid=c["guild_id"]
        t=lambda value:translate_ui(value,c.get("language","de"))
        self.guild_lookup_budget={k:v for k,v in self.guild_lookup_budget.items() if now-v[0]<60}
        start,count=self.guild_lookup_budget.get(gid,(now,0))
        if count>=12 or self.lookup_pending>=16:return t("Rezeptabfrage ausgelastet. Bitte später erneut versuchen.")
        self.guild_lookup_budget[gid]=(start,count+1)
        self.lookup_pending+=1
        try:
            async with self.lookup_lock:
                try:matches=await asyncio.to_thread(lookup,c,query)
                except Exception as exc:
                    log.warning("Recipe lookup failed (%s)",type(exc).__name__)
                    return t("Rezeptabfrage momentan nicht verfügbar.")
        finally:self.lookup_pending-=1
        latest=current_config(c["guild_id"])
        if not active(latest) or not self.recipe_actor_allowed(latest,actor) or latest["server_id"]!=c["server_id"] or latest["recipe_channel"]!=c["recipe_channel"]:return t("Rezeptabfrage wurde deaktiviert.")
        classes=await asyncio.to_thread(class_map_for,one,c)
        if not self.recipe_actor_allowed(latest,actor):return t("Discord-Integration oder Gildenzugang nicht verfügbar.")
        return answer(matches,classes,self.class_icons,c.get("language","de"))
    async def on_message(self,message):
        if not READ_CONTENT or not message.guild or message.author.bot or message.webhook_id:return
        c=self.recipe_config(message.guild.id,message.channel.id)
        if not c or not publication_allowed(c,"recipes_read"):return
        q=recipe_question(message.content)
        if q and self.permit_lookup(message.author.id):
            result=await self.search(c,q,message.author.id)
            if not publication_target(c,"recipes_read","recipe_channel"):return
            await message.reply(result,mention_author=False,allowed_mentions=MENTIONS)
    async def channel(self,c,field):
        value=c.get(field,"")
        if not value:return None
        channel=self.get_channel(int(value))
        if channel is None:
            try:channel=await self.fetch_channel(int(value))
            except discord.HTTPException:return None
        return channel if allowed(c,channel) else None
    async def remove_post(self,p):
        c={"server_id":p["server_id"],"raid_channel":p["channel_id"]}
        channel=await self.channel(c,"raid_channel")
        if not channel:return False
        try:
            msg=await channel.fetch_message(int(p["message_id"]))
            if msg.author.id==self.user.id:await msg.delete()
        except discord.NotFound:pass
        except discord.HTTPException:return False
        write("DELETE FROM discord_raid_posts WHERE guild_id=%s AND event_id=%s AND message_id=%s",(p["guild_id"],p["event_id"],p["message_id"]))
        return True
    async def sync_board(self,c,upcoming,event_ids=None):
        gid=c["guild_id"]
        channel=await self.channel(c,"raid_channel") if active(c) else None
        selected=upcoming[:25] if channel else []
        ids={e["id"] for e in selected}
        for p in rows("SELECT * FROM discord_raid_posts WHERE guild_id=%s",(gid,)):
            if event_ids is not None and p["event_id"] not in event_ids:continue
            if not channel or p["channel_id"]!=str(channel.id) or p["server_id"]!=c["server_id"] or p["event_id"] not in ids:
                await self.remove_post(p)
        if not channel:return
        verify=event_ids is None and time.monotonic()-self.board_verified.get(gid,-600)>=600
        role_map={}
        class_map=class_map_for(one,c) if c["participant_names"] else {}
        for e in selected:
            if event_ids is not None and e["id"] not in event_ids:continue
            latest=current_config(gid)
            if not active(latest) or not publication_allowed(latest,"events_read") or any(latest[k]!=c[k] for k in ("server_id","raid_channel","participant_names")):return
            if one("SELECT 1 FROM hidden_events WHERE guild_id=%s AND event_id=%s",(gid,e["id"])):continue
            embed=raid_embed(e,c,role_map,class_map,self.class_icons,getattr(self,"spec_icons",{}),getattr(self,"role_icons",{}))
            interactive=signup_open(e,c)
            fingerprint=(str(e["revision"])+":" if interactive else "")+stable_key(embed.to_dict())
            p=one("SELECT * FROM discord_raid_posts WHERE guild_id=%s AND event_id=%s",(gid,e["id"]))
            unchanged=bool(p and p["channel_id"]==str(channel.id) and p["server_id"]==c["server_id"] and p["fingerprint"]==fingerprint)
            if unchanged and not verify:continue
            if p and (p["channel_id"]!=str(channel.id) or p["server_id"]!=c["server_id"]):continue
            msg=None
            if p:
                try:
                    existing=await channel.fetch_message(int(p["message_id"]))
                    if existing.author.id==self.user.id:
                        # Only clear reactions on our own tracked raid messages.
                        await clear_raid_reactions(existing,self.user)
                        if not publication_target(c,"events_read","raid_channel",e["id"]):return
                        if unchanged:continue
                        msg=await existing.edit(embed=embed,allowed_mentions=MENTIONS,view=SignupBoard(self) if interactive else None)
                except discord.NotFound:pass
            if msg is None:
                if not publication_target(c,"events_read","raid_channel",e["id"]):return
                msg=await channel.send(embed=embed,allowed_mentions=MENTIONS,view=SignupBoard(self) if interactive else None)
            write("INSERT INTO discord_raid_posts VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT(guild_id,event_id) DO UPDATE SET server_id=excluded.server_id,channel_id=excluded.channel_id,message_id=excluded.message_id,fingerprint=excluded.fingerprint",(gid,e["id"],c["server_id"],str(channel.id),str(msg.id),fingerprint))
        if verify:self.board_verified[gid]=time.monotonic()
    async def sync_news(self,c,upcoming):
        if not active(c):return
        channel=await self.channel(c,"news_channel")
        if not channel:return
        gid=c["guild_id"]; channel_id=str(channel.id)
        class_map=class_map_for(one,c) if c["loot_news"] else {}
        for kind,enabled,entries in (("event",c["event_news"],upcoming),("loot",c["loot_news"],loot(c) if c["loot_news"] else [])):
            if not enabled:continue
            # Do not baseline until a real source snapshot exists.
            with connect() as db:
                source = snapshot_record(db, c["realm"], c["name"]) if kind == "event" else db.execute("SELECT exported FROM guild_view_data WHERE guild_id=%s AND module='loot'", (gid,)
                ).fetchone()
            if not source:continue
            pairs=[(str(e["id"]) if kind=="event" else stable_key([e.get("character"),e.get("itemId"),e.get("timestamp")]),e) for e in entries]
            with connect() as db:
                if not db.execute("SELECT 1 FROM discord_baseline WHERE guild_id=%s AND kind=%s AND channel=%s",(gid,kind,channel_id)).fetchone():
                    execute_many(db, "INSERT INTO discord_seen VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING",[(gid,kind,channel_id,k) for k,_ in pairs])
                    db.execute("INSERT INTO discord_baseline VALUES (%s,%s,%s) ON CONFLICT DO NOTHING",(gid,kind,channel_id))
                    continue
            sent=0
            for key,e in pairs:
                if sent>=3:break
                if one("SELECT 1 FROM discord_seen WHERE guild_id=%s AND kind=%s AND channel=%s AND event_key=%s",(gid,kind,channel_id,key)):continue
                latest=current_config(gid)
                if not active(latest) or not publication_allowed(latest,"events_read" if kind=="event" else "loot_read") or latest["news_channel"]!=channel_id or latest["server_id"]!=c["server_id"] or not latest["event_news" if kind=="event" else "loot_news"]:return
                attachment=None
                if kind=="event":
                    # Recheck hidden events before publication.
                    if one("SELECT 1 FROM hidden_events WHERE guild_id=%s AND event_id=%s",(gid,e["id"])):continue
                    embed=discord.Embed(title=translate_ui("Neues Event:",c.get("language","de"))+" "+plain(e["title"],230),description="<t:"+str(time_stamp(e["startTime"],c))+":F>",color=0xc6a568,url=BASE+"/guild")
                else:
                    item=one("SELECT name,quality,icon FROM item_catalog WHERE id=%s",(e["itemId"],))
                    if not item and worker_mode() == "embedded":
                        await asyncio.to_thread(refresh_items,connect)
                        item=one("SELECT name,quality,icon FROM item_catalog WHERE id=%s",(e["itemId"],))
                    embed,attachment=await asyncio.to_thread(loot_embed,connect,e,item,class_map,self.class_icons,BASE)
                try:
                    latest=current_config(gid)
                    if not active(latest) or not publication_allowed(latest,"events_read" if kind=="event" else "loot_read") or latest["news_channel"]!=channel_id or latest["server_id"]!=c["server_id"] or not latest["event_news" if kind=="event" else "loot_news"]:return
                    key_scope="events_read" if kind=="event" else "loot_read"
                    event_id=e["id"] if kind=="event" else None
                    if not publication_target(c,key_scope,"news_channel",event_id):return
                    me=channel.guild.me
                    if attachment and me is not None and channel.permissions_for(me).attach_files:
                        try:
                            await channel.send(embed=embed,file=attachment,allowed_mentions=MENTIONS)
                        except discord.Forbidden:
                            if not publication_target(c,key_scope,"news_channel",event_id):return
                            embed.set_image(url=None)
                            await channel.send(embed=embed,allowed_mentions=MENTIONS)
                    else:
                        if attachment:embed.set_image(url=None)
                        await channel.send(embed=embed,allowed_mentions=MENTIONS)
                    write("INSERT INTO discord_seen VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING",(gid,kind,channel_id,key))
                    sent+=1
                finally:
                    if attachment:attachment.close()
    async def sync_reminders(self,c):
        if not active(c):return
        channel=await self.channel(c,"raid_channel")
        if not channel:return
        now=int(time.time())
        gid=c["guild_id"];channel_id=str(channel.id)
        for e in events(c):
            minutes=e.get("reminderMinutes",0)
            if not minutes or e.get("source")!="web":continue
            start=time_stamp(e["startTime"],c)
            # Do not send outdated reminders after a long downtime or event start.
            if not start-minutes*60<=now<start:continue
            key=stable_key([e["id"],e["startTime"],minutes])
            if one("SELECT 1 FROM discord_seen WHERE guild_id=%s AND kind='reminder' AND channel=%s AND event_key=%s",(gid,channel_id,key)):continue
            latest=current_config(gid)
            if not active(latest) or latest["raid_channel"]!=channel_id or latest["server_id"]!=c["server_id"]:return
            current=next((x for x in events(latest) if x["id"]==e["id"] and x.get("revision")==e.get("revision")),None)
            if not current:continue
            t=lambda value:translate_ui(value,c.get("language","de"))
            embed=discord.Embed(title="⏰ "+t("Raid-Erinnerung:")+" "+plain(e["title"],220),description=f"{t('Beginn')} <t:{start}:R> · <t:{start}:F>\n[{t('Termin in Guildwatch')}]({BASE}/guild#{e['id']})",color=0xc6a568)
            if not publication_target(c,"events_read","raid_channel",e["id"]):return
            await channel.send(embed=embed,allowed_mentions=MENTIONS)
            write("INSERT INTO discord_seen VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING",(gid,"reminder",channel_id,key))
    async def run_board_updates(self):
        await self.wait_until_ready()
        while not self.is_closed():
            batch=await self.board_wakeups.batch()
            await self.wait_until_ready()
            async with self.board_lock:
                for gid,event_ids in batch.items():
                    try:
                        c=current_config(gid)
                        if not active(c):continue
                        # Full current visibility/order, targeted write for changed events only.
                        # Permission and channel checks inside sync_board remain authoritative.
                        await self.sync_board(c,events(c),event_ids=event_ids)
                    except Exception as exc:
                        # The 60s fallback retries; no busy loop or duplicate concurrent sends.
                        log.warning("Triggered Discord raid view failed (%s)",type(exc).__name__)

    async def close(self):
        self.sync_loop.cancel()
        self.board_listener_stop.set()
        if self.board_update_task:
            self.board_update_task.cancel()
            await asyncio.gather(self.board_update_task,return_exceptions=True)
        if self.board_listener_task:
            await asyncio.gather(self.board_listener_task,return_exceptions=True)
        await super().close()

    @tasks.loop(seconds=raid_board_updates.FALLBACK_SECONDS)
    async def sync_loop(self):
        from diagnostics import report
        report(connect,"discord_gateway","ok" if self.is_ready() else "disconnected")
        for c in configs():
            try:
                upcoming=events(c) if active(c) else []
            except Exception as exc:
                log.warning("Could not read Discord calendar (%s)",type(exc).__name__)
                continue
            try:
                async with self.board_lock:
                    # Re-read after acquiring the lock: a triggered writer may have
                    # reconciled newer data while this fallback was waiting.
                    latest=current_config(c["guild_id"])
                    if latest:
                        current_events=events(latest) if active(latest) else []
                        await self.sync_board(latest,current_events)
                report(connect,"discord_board","ok" if active(c) else "skipped",c["guild_id"])
            except Exception as exc:
                report(connect,"discord_board","error",c["guild_id"])
                log.warning("Discord raid view failed (%s)",type(exc).__name__)
            try:
                await self.sync_news(c,upcoming)
                report(connect,"discord_news","ok" if active(c) else "skipped",c["guild_id"])
            except Exception as exc:
                report(connect,"discord_news","error",c["guild_id"])
                log.warning("Discord news failed (%s)",type(exc).__name__)
            try:
                await self.sync_reminders(c)
                report(connect,"discord_reminders","ok" if active(c) else "skipped",c["guild_id"])
            except Exception as exc:
                report(connect,"discord_reminders","error",c["guild_id"])
                log.warning("Discord reminders failed (%s)",type(exc).__name__)
    @sync_loop.before_loop
    async def before_sync(self):
        await self.wait_until_ready()

if __name__=="__main__":
    if not TOKEN:raise SystemExit("DISCORD_BOT_TOKEN is required for the optional bot service")
    if not BASE:raise SystemExit("Configure the public HTTPS origin before starting the optional bot service")
    GuildsyncBot().run(TOKEN,log_handler=None)

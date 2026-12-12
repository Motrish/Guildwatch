"""One bot process; shares the portal's persistent SQLite database."""
import asyncio
import datetime as dt
import json
import logging
import os
import sqlite3
import time
from zoneinfo import ZoneInfo
import discord
from discord import app_commands
from discord.ext import tasks
from app import connect, STATUS, app
from werkzeug.exceptions import HTTPException
import raid_signup
from discord_support import recipe_question, rank_recipes, stable_key, unlink_discord, link_guild
from discord_oauth import bot_settings
from wow_assets import refresh_items
from characters import role_labels
from discord_visuals import class_token, character_name, class_map_for, provision_icons, loot_embed

logging.basicConfig(level=logging.INFO)
log=logging.getLogger("guildsync.discord")
TOKEN=bot_settings(connect)["token"].strip()
from blizzard_config import settings as blizzard_settings
BASE=(blizzard_settings()["origin"] or os.environ.get("GUILDSYNC_PUBLIC_URL","https://guildsync.motrish.de")).rstrip("/")
READ_CONTENT=os.environ.get("DISCORD_MESSAGE_CONTENT","0")=="1"
MENTIONS=discord.AllowedMentions.none()
intents=discord.Intents.none()
intents.guilds=True
intents.guild_messages=True
intents.guild_reactions=True
intents.message_content=READ_CONTENT

def rows(sql,args=()):
    with connect() as db:
        db.row_factory=sqlite3.Row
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
    records = rows(query) if gid is None else rows(query+" AND g.id=?", (gid,))
    for record in records:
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
def events(c):
    gid=c["guild_id"]
    row=one("SELECT payload FROM snapshots WHERE realm=? COLLATE NOCASE AND guild=? COLLATE NOCASE",(c["realm"],c["name"]))
    hidden={r["event_id"] for r in rows("SELECT event_id FROM hidden_events WHERE guild_id=?",(gid,))}
    now=dt.datetime.now(ZoneInfo(c["timezone"])).replace(tzinfo=None)
    data=json.loads(row["payload"]) if row else {"events":[]}
    return sorted([e for e in data["events"] if e["id"] not in hidden and dt.datetime.fromisoformat(e["startTime"]).date()>=now.date()],key=lambda e:e["startTime"])
def loot(c):
    row=one("SELECT payload FROM guild_view_data WHERE guild_id=? AND module='loot'",(c["guild_id"],))
    return json.loads(row["payload"]) if row else []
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

def raid_embed(e,c,role_map,class_map=None,icons=None):
    class_map=class_map or {}
    icons=icons or {}
    title=plain(e["title"],240)
    embed=discord.Embed(title=title or "Gildenveranstaltung",url=BASE+"/guild/"+c["guild_id"]+"#"+e["id"],color=0xc6a568)
    embed.description="<t:"+str(time_stamp(e["startTime"],c))+":F>"
    if e.get("description"):embed.description+="\n"+plain(e["description"],350)
    if e.get("participantsComplete"):
        ps=e.get("participants",[])
        signed=[p for p in ps if p.get("status") in raid_signup.ATTENDING]
        total=f"{len(signed)} / {e['capacity']}" if e.get("capacity") else str(len(signed))
        roles=[sum(p.get("role")==r for p in signed) for r in raid_signup.ROLES]
        limits=e.get("roleLimits",{})
        counts=[str(n)+(f"/{limits[r]}" if limits.get(r) else "") for r,n in zip(raid_signup.ROLES,roles)]
        embed.add_field(name="Zusagen · "+total,value=f"🛡️ Tanks {counts[0]} · 💚 Heiler {counts[1]} · ⚔️ DPS {counts[2]} · {len(ps)} Antworten",inline=False)
        if c["participant_names"]:
            groups={}
            for p in ps:
                label=({"T":"🛡️ Tanks","H":"💚 Heiler","D":"⚔️ DPS"}.get(p.get("role"),"Zusagen") if p.get("status") in raid_signup.ATTENDING else STATUS.get(p.get("status"),"Unbekannt"))
                role=" / ".join(role_labels(p.get("role") or role_map.get(p["name"].casefold(),"")))
                token=class_token(p.get("classToken"),p.get("class"),p.get("className"),class_map.get(p["name"].casefold()))
                name=character_name(p["name"],token,icons)
                cls="" if token in icons else plain(p.get("className","") or token,35)
                suffix=" · ".join(x for x in (cls,role,"Verspätet" if p.get("status")==9 else "") if x)
                groups.setdefault(label,[]).append((p["name"].casefold(),name+(" · "+suffix if suffix else "")))
            for label,names in sorted(groups.items(),key=lambda item: (["🛡️ Tanks","💚 Heiler","⚔️ DPS","Zusagen","Ersatzbank","Unsicher","Abgelehnt"].index(item[0]) if item[0] in ["🛡️ Tanks","💚 Heiler","⚔️ DPS","Zusagen","Ersatzbank","Unsicher","Abgelehnt"] else 99,item[0])):
                # Stay comfortably inside Discord's field and aggregate limits.
                buf=[]; size=0
                for _,name in sorted(names):
                    if size+len(name)+2>340:break
                    buf.append(name);size+=len(name)+2
                if len(buf)<len(names):buf.append(f"… +{len(names)-len(buf)} weitere")
                embed.add_field(name=f"{label} ({len(names)})",value="\n".join(buf) or "–",inline=True)
        if e.get("participantsStale"):embed.set_footer(text="Teilnehmerdaten aus vorherigem Export · Nur Ansicht")
        else:embed.set_footer(text="Guildwatch · Anmeldung offen" if signup_open(e,c) else "Guildwatch · Anmeldung geschlossen / Nur Ansicht")
    else:embed.set_footer(text="Teilnehmerliste nicht verfügbar · Nur Ansicht")
    if signup_open(e,c):
        if e.get("signupDeadline"):
            deadline=time_stamp(e["startTime"],c)-e["signupDeadline"]*60
            embed.add_field(name="Anmeldeschluss",value=f"<t:{deadline}:R>",inline=False)
        embed.add_field(name="Teilnahme",value="✅ Zusagen · 🛡️ Tank · 💚 Heiler · ⚔️ DPS\n❔ Unsicher · ❌ Absagen · 🪑 Ersatzbank · 🕒 Verspätet · ↩️ Zurückziehen\nReactions sind Aktionen. Ohne vorige Rolle gilt DPS; Charakter / Rolle erlaubt eine genaue Auswahl.",inline=False)
        if icons:
            embed.add_field(name="WoW-Klassen",value=" ".join(icons[k] for k in sorted(icons))+"\nKlassen-Reaction: eigenen Charakter dieser Klasse anmelden, falls verfügbar.",inline=False)
    return embed
def lookup(c,query):
    from battlenet import cached_roster
    from armory_v2 import cached_guild_professions, search_guild_recipes
    with connect() as db:
        roster = cached_roster(db,c["guild_id"])
    profiles = cached_guild_professions(connect,c["realm"],roster)
    return rank_recipes(search_guild_recipes(profiles,q=query),query)

def answer(matches,class_map=None,icons=None):
    class_map=class_map or {}
    icons=icons or {}
    if not matches:return "Kein passendes Rezept in den synchronisierten Gildendaten gefunden."
    lines=[]
    footer="\n\n*Gespeicherte Daten – keine Live-Verfügbarkeit.*"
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

def signup_message(status):
    return "Antwort zurückgezogen." if status=="remove" else "Gespeichert: "+STATUS[int(status)]

class SignupSelection(discord.ui.View):
    def __init__(self,actor,context,revision,people,old,classes,icons):
        super().__init__(timeout=180)
        self.actor=actor;self.context=context;self.revision=revision
        self.key=None;self.role=old["role"] if old else "D";self.status=str(old["status"]) if old and str(old["status"]) in raid_signup.STATUSES else "6"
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
            await interaction.response.defer()
        character.callback=set_character;self.add_item(character)
        role=discord.ui.Select(placeholder="Rolle auswählen",row=1,options=[discord.SelectOption(label=l,value=k,emoji=e,default=self.role==k) for k,l,e in (("T","Tank","🛡️"),("H","Heiler","💚"),("D","DPS","⚔️"))])
        async def set_role(interaction):
            self.role=role.values[0];await interaction.response.defer()
        role.callback=set_role;self.add_item(role)
        status=discord.ui.Select(placeholder="Teilnahmestatus",row=2,options=[discord.SelectOption(label=STATUS[int(s)],value=s,default=self.status==s) for s in ("6","8","2","5","9")])
        async def set_status(interaction):
            self.status=status.values[0];await interaction.response.defer()
        status.callback=set_status;self.add_item(status)
    async def interaction_check(self,interaction):
        return interaction.user.id==self.actor
    @discord.ui.button(label="Antwort speichern",style=discord.ButtonStyle.success,row=3)
    async def submit(self,interaction,button):
        if not self.key:
            await interaction.response.send_message("Bitte zuerst einen Charakter wählen.",ephemeral=True);return
        await interaction.response.defer(ephemeral=True)
        try:
            result=await asyncio.to_thread(raid_signup.discord_respond,connect,*self.context,self.status,self.role,self.key,self.revision,app.config["GUILD_STORAGE_LIMIT"])
            await interaction.edit_original_response(content=signup_message(result),view=None)
            self.stop()
        except HTTPException as exc:
            await interaction.followup.send(exc.description,ephemeral=True)

class SignupBoard(discord.ui.View):
    def __init__(self,bot):
        super().__init__(timeout=None);self.bot=bot
    @discord.ui.button(label="Charakter / Rolle",emoji="🎮",style=discord.ButtonStyle.primary,custom_id="gw:raid:choose")
    async def choose(self,interaction,button):
        if not interaction.guild_id or not interaction.message:return
        await interaction.response.defer(ephemeral=True,thinking=True)
        context=tuple(map(str,(interaction.guild_id,interaction.channel_id,interaction.message.id,interaction.user.id)))
        try:
            gid,revision,people,old=await asyncio.to_thread(raid_signup.discord_choices,connect,*context)
            if not people:
                await interaction.followup.send("Keine verifizierten Gildencharaktere. "+BASE+"/my-characters",ephemeral=True);return
            classes=await asyncio.to_thread(class_map_for,one,{"guild_id":gid})
            view=SignupSelection(interaction.user.id,context,revision,people,old,classes,self.bot.class_icons)
            await interaction.followup.send("Wähle Charakter, Rolle und Status."+(" Weitere Charaktere findest du auf der Website." if len(people)>25 else ""),view=view,ephemeral=True)
        except HTTPException as exc:
            await interaction.followup.send(exc.description,ephemeral=True)
    @discord.ui.button(label="Antwort zurückziehen",emoji="↩️",style=discord.ButtonStyle.secondary,custom_id="gw:raid:remove")
    async def remove(self,interaction,button):
        if not interaction.guild_id or not interaction.message:return
        await interaction.response.defer(ephemeral=True,thinking=True)
        try:
            result=await asyncio.to_thread(raid_signup.discord_respond,connect,*map(str,(interaction.guild_id,interaction.channel_id,interaction.message.id,interaction.user.id)),"remove")
            await interaction.followup.send(signup_message(result),ephemeral=True)
        except HTTPException as exc:
            await interaction.followup.send(exc.description,ephemeral=True)

class GuildsyncBot(discord.Client):
    def __init__(self):
        super().__init__(intents=intents,allowed_mentions=MENTIONS)
        self.tree=app_commands.CommandTree(self)
        self.cooldowns={}
        self.class_icons={}
        self.board_verified={}
        self.lookup_lock=asyncio.Lock()
        self.lookup_pending=0
        self.guild_lookup_budget={}
        self.news_cursor={}
        @self.tree.command(name="rezept",description="Handwerker für ein WoW-Rezept suchen")
        @app_commands.describe(suche="Rezeptname, Gegenstand oder ID")
        async def recipe(interaction:discord.Interaction,suche:str):
            c=self.recipe_config(interaction.guild_id,interaction.channel_id)
            if not c:
                await interaction.response.send_message("Rezeptabfrage ist in diesem Kanal nicht aktiviert.",ephemeral=True);return
            if len(suche)>160:
                await interaction.response.send_message("Bitte kürzere Suchanfrage verwenden.",ephemeral=True);return
            if not self.permit_lookup(interaction.user.id):
                await interaction.response.send_message("Bitte kurz warten, bevor du erneut suchst.",ephemeral=True);return
            await interaction.response.defer()
            result=await self.search(c,suche)
            await interaction.followup.send(result,allowed_mentions=MENTIONS)
        @self.tree.command(name="guildwatch-verknuepfen",description="Discord mit deinem Guildwatch-Konto verknüpfen")
        @app_commands.guild_only()
        async def link(interaction:discord.Interaction):
            if not interaction.guild_id or interaction.user.bot:
                await interaction.response.send_message("Nur auf einem verbundenen Gildenserver verfügbar.",ephemeral=True);return
            await interaction.response.defer(ephemeral=True,thinking=True)
            with connect() as db:
                available=link_guild(db,str(interaction.guild_id))
            message=("Verbinde dein Discord-Konto sicher über OAuth2: "+BASE+"/account#discord-account" if available else "Guildwatch ist auf diesem Discord-Server nicht aktiv.")
            await interaction.followup.send(message,ephemeral=True,allowed_mentions=MENTIONS)

        @self.tree.command(name="guildwatch-trennen",description="Deine Guildwatch-Kontoverknüpfung entfernen")
        @app_commands.guild_only()
        async def unlink(interaction:discord.Interaction):
            if not interaction.guild_id or interaction.user.bot:
                await interaction.response.send_message("Nur auf einem verbundenen Gildenserver verfügbar.",ephemeral=True);return
            await interaction.response.defer(ephemeral=True,thinking=True)
            status=await asyncio.to_thread(unlink_discord,connect,str(interaction.guild_id),str(interaction.user.id))
            message="Discord-Verknüpfung und offene Codes entfernt." if status=="unlinked" else "Guildwatch ist auf diesem Discord-Server nicht aktiv."
            await interaction.followup.send(message,ephemeral=True,allowed_mentions=MENTIONS)
    async def setup_hook(self):
        self.add_view(SignupBoard(self))
        try:await self.tree.sync()
        except discord.HTTPException:log.exception("Could not register slash command")
        self.sync_loop.start()
        self.class_icon_loop.start()
    @tasks.loop(minutes=5)
    async def class_icon_loop(self):
        await provision_icons(self,self.class_icons)
    @class_icon_loop.before_loop
    async def before_class_icons(self):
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
    async def search(self,c,query):
        now=time.monotonic();gid=c["guild_id"]
        self.guild_lookup_budget={k:v for k,v in self.guild_lookup_budget.items() if now-v[0]<60}
        start,count=self.guild_lookup_budget.get(gid,(now,0))
        if count>=12 or self.lookup_pending>=16:return "Rezeptabfrage ausgelastet. Bitte später erneut versuchen."
        self.guild_lookup_budget[gid]=(start,count+1)
        self.lookup_pending+=1
        try:
            async with self.lookup_lock:
                try:matches=await asyncio.to_thread(lookup,c,query)
                except Exception:
                    log.exception("Recipe lookup failed")
                    return "Rezeptabfrage momentan nicht verfügbar."
        finally:self.lookup_pending-=1
        latest=current_config(c["guild_id"])
        if not active(latest) or latest["server_id"]!=c["server_id"] or latest["recipe_channel"]!=c["recipe_channel"]:return "Rezeptabfrage wurde deaktiviert."
        return answer(matches,await asyncio.to_thread(class_map_for,one,c),self.class_icons)
    async def on_message(self,message):
        if not READ_CONTENT or not message.guild or message.author.bot or message.webhook_id:return
        c=self.recipe_config(message.guild.id,message.channel.id)
        if not c:return
        q=recipe_question(message.content)
        if q and self.permit_lookup(message.author.id):
            result=await self.search(c,q)
            await message.reply(result,mention_author=False,allowed_mentions=MENTIONS)
    async def on_raw_reaction_add(self,payload):
        if not payload.guild_id or payload.user_id==self.user.id or (payload.member and payload.member.bot):return
        token=None
        if payload.emoji.id:
            token=next((key for key,emoji in self.class_icons.items() if discord.PartialEmoji.from_str(emoji).id==payload.emoji.id),None)
            if not token:return
            action=("6",None)
        else:
            action=raid_signup.REACTIONS.get((payload.emoji.name or "").replace("\ufe0f",""))
            if not action:return
        context=tuple(map(str,(payload.guild_id,payload.channel_id,payload.message_id,payload.user_id)))
        if not await asyncio.to_thread(one,"SELECT 1 FROM discord_raid_posts WHERE server_id=? AND channel_id=? AND message_id=?",context[:3]):return
        try:
            result=await asyncio.to_thread(raid_signup.discord_respond,connect,*context,*action,limit=app.config["GUILD_STORAGE_LIMIT"],class_token=token)
            message=signup_message(result)
        except HTTPException as exc:
            message=exc.description+" "+BASE+"/account#discord-account" if exc.code==403 else exc.description
        except Exception:
            log.exception("Discord signup failed")
            message="Anmeldung fehlgeschlagen."
        try:
            channel=self.get_channel(payload.channel_id) or await self.fetch_channel(payload.channel_id)
            post=await channel.fetch_message(payload.message_id)
            if post.author.id==self.user.id:await post.remove_reaction(payload.emoji,discord.Object(id=payload.user_id))
        except discord.HTTPException:pass
        # Notify privately for errors and automatic bench; ordinary changes appear in the board.
        if not message.startswith("Gespeichert:") or message=="Gespeichert: Ersatzbank":
            try:
                user=payload.member or await self.fetch_user(payload.user_id)
                await user.send(message,allowed_mentions=MENTIONS)
            except discord.HTTPException:pass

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
        write("DELETE FROM discord_raid_posts WHERE guild_id=? AND event_id=? AND message_id=?",(p["guild_id"],p["event_id"],p["message_id"]))
        return True
    async def sync_board(self,c,upcoming):
        gid=c["guild_id"]
        channel=await self.channel(c,"raid_channel") if active(c) else None
        selected=upcoming[:25] if channel else []
        ids={e["id"] for e in selected}
        for p in rows("SELECT * FROM discord_raid_posts WHERE guild_id=?",(gid,)):
            if not channel or p["channel_id"]!=str(channel.id) or p["server_id"]!=c["server_id"] or p["event_id"] not in ids:
                await self.remove_post(p)
        if not channel:return
        verify=time.monotonic()-self.board_verified.get(gid,-600)>=600
        role_map={}
        class_map=class_map_for(one,c) if c["participant_names"] else {}
        for e in selected:
            latest=current_config(gid)
            if not active(latest) or any(latest[k]!=c[k] for k in ("server_id","raid_channel","participant_names")):return
            if one("SELECT 1 FROM hidden_events WHERE guild_id=? AND event_id=?",(gid,e["id"])):continue
            embed=raid_embed(e,c,role_map,class_map,self.class_icons)
            interactive=signup_open(e,c)
            fingerprint=(str(e["revision"])+":" if interactive else "")+stable_key(embed.to_dict())
            p=one("SELECT * FROM discord_raid_posts WHERE guild_id=? AND event_id=?",(gid,e["id"]))
            unchanged=bool(p and p["channel_id"]==str(channel.id) and p["server_id"]==c["server_id"] and p["fingerprint"]==fingerprint)
            if unchanged and not verify:continue
            if p and (p["channel_id"]!=str(channel.id) or p["server_id"]!=c["server_id"]):continue
            msg=None
            if p:
                try:
                    existing=await channel.fetch_message(int(p["message_id"]))
                    if existing.author.id==self.user.id:
                        if unchanged:
                            if interactive:await self.ensure_signup_reactions(existing)
                            continue
                        msg=await existing.edit(embed=embed,allowed_mentions=MENTIONS,view=SignupBoard(self) if interactive else None)
                        if not interactive and p["fingerprint"].partition(":")[1]:
                            try:await existing.clear_reactions()
                            except discord.HTTPException:pass
                except discord.NotFound:pass
            if msg is None:msg=await channel.send(embed=embed,allowed_mentions=MENTIONS,view=SignupBoard(self) if interactive else None)
            write("INSERT INTO discord_raid_posts VALUES (?,?,?,?,?,?) ON CONFLICT(guild_id,event_id) DO UPDATE SET server_id=excluded.server_id,channel_id=excluded.channel_id,message_id=excluded.message_id,fingerprint=excluded.fingerprint",(gid,e["id"],c["server_id"],str(channel.id),str(msg.id),fingerprint))
            if interactive:await self.ensure_signup_reactions(msg)
        if verify:self.board_verified[gid]=time.monotonic()
    async def ensure_signup_reactions(self,msg):
        existing={str(r.emoji).replace("\ufe0f","") for r in msg.reactions if r.me}
        for emoji in raid_signup.REACTION_DISPLAY:
            if emoji.replace("\ufe0f","") not in existing:
                try:await msg.add_reaction(emoji)
                except discord.HTTPException:
                    log.warning("Cannot add raid reactions; check Discord permissions")
                    return
        existing_ids={getattr(r.emoji,"id",None) for r in msg.reactions if r.me}
        for icon in self.class_icons.values():
            emoji=discord.PartialEmoji.from_str(icon)
            if emoji.id and emoji.id not in existing_ids:
                try:await msg.add_reaction(emoji)
                except discord.HTTPException:
                    log.info("Class emoji reaction unavailable; use character selector")
                    break
    async def sync_news(self,c,upcoming):
        if not active(c):return
        channel=await self.channel(c,"news_channel")
        if not channel:return
        gid=c["guild_id"]; channel_id=str(channel.id)
        class_map=class_map_for(one,c) if c["loot_news"] else {}
        for kind,enabled,entries in (("event",c["event_news"],upcoming),("loot",c["loot_news"],loot(c) if c["loot_news"] else [])):
            if not enabled:continue
            # Do not baseline until a real source snapshot exists.
            source=one("SELECT exported FROM snapshots WHERE realm=? COLLATE NOCASE AND guild=? COLLATE NOCASE",(c["realm"],c["name"])) if kind=="event" else one("SELECT exported FROM guild_view_data WHERE guild_id=? AND module='loot'",(gid,))
            if not source:continue
            pairs=[(str(e["id"]) if kind=="event" else stable_key([e.get("character"),e.get("itemId"),e.get("timestamp")]),e) for e in entries]
            with connect() as db:
                if not db.execute("SELECT 1 FROM discord_baseline WHERE guild_id=? AND kind=? AND channel=?",(gid,kind,channel_id)).fetchone():
                    db.executemany("INSERT OR IGNORE INTO discord_seen VALUES (?,?,?,?)",[(gid,kind,channel_id,k) for k,_ in pairs])
                    db.execute("INSERT OR IGNORE INTO discord_baseline VALUES (?,?,?)",(gid,kind,channel_id))
                    continue
            sent=0
            for key,e in pairs:
                if sent>=3:break
                if one("SELECT 1 FROM discord_seen WHERE guild_id=? AND kind=? AND channel=? AND event_key=?",(gid,kind,channel_id,key)):continue
                latest=current_config(gid)
                if not active(latest) or latest["news_channel"]!=channel_id or latest["server_id"]!=c["server_id"] or not latest["event_news" if kind=="event" else "loot_news"]:return
                attachment=None
                if kind=="event":
                    # Recheck hidden events before publication.
                    if one("SELECT 1 FROM hidden_events WHERE guild_id=? AND event_id=?",(gid,e["id"])):continue
                    embed=discord.Embed(title="Neues Event: "+plain(e["title"],230),description="<t:"+str(time_stamp(e["startTime"],c))+":F>",color=0xc6a568,url=BASE+"/guild/"+gid)
                else:
                    item=one("SELECT name,quality,icon FROM item_catalog WHERE id=?",(e["itemId"],))
                    if not item:
                        await asyncio.to_thread(refresh_items,connect)
                        item=one("SELECT name,quality,icon FROM item_catalog WHERE id=?",(e["itemId"],))
                    embed,attachment=await asyncio.to_thread(loot_embed,connect,e,item,class_map,self.class_icons,BASE)
                try:
                    latest=current_config(gid)
                    if not active(latest) or latest["news_channel"]!=channel_id or latest["server_id"]!=c["server_id"] or not latest["event_news" if kind=="event" else "loot_news"]:return
                    me=channel.guild.me
                    if attachment and me is not None and channel.permissions_for(me).attach_files:
                        try:
                            await channel.send(embed=embed,file=attachment,allowed_mentions=MENTIONS)
                        except discord.Forbidden:
                            embed.set_image(url=None)
                            await channel.send(embed=embed,allowed_mentions=MENTIONS)
                    else:
                        if attachment:embed.set_image(url=None)
                        await channel.send(embed=embed,allowed_mentions=MENTIONS)
                    write("INSERT OR IGNORE INTO discord_seen VALUES (?,?,?,?)",(gid,kind,channel_id,key))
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
            if one("SELECT 1 FROM discord_seen WHERE guild_id=? AND kind='reminder' AND channel=? AND event_key=?",(gid,channel_id,key)):continue
            latest=current_config(gid)
            if not active(latest) or latest["raid_channel"]!=channel_id or latest["server_id"]!=c["server_id"]:return
            current=next((x for x in events(latest) if x["id"]==e["id"] and x.get("revision")==e.get("revision")),None)
            if not current:continue
            embed=discord.Embed(title="⏰ Raid-Erinnerung: "+plain(e["title"],220),description=f"Beginn <t:{start}:R> · <t:{start}:F>\n[Termin in Guildwatch]({BASE}/guild/{gid}#{e['id']})",color=0xc6a568)
            await channel.send(embed=embed,allowed_mentions=MENTIONS)
            write("INSERT OR IGNORE INTO discord_seen VALUES (?,?,?,?)",(gid,"reminder",channel_id,key))
    @tasks.loop(seconds=30)
    async def sync_loop(self):
        for c in configs():
            try:
                upcoming=events(c) if active(c) else []
            except Exception:
                log.exception("Could not read Discord calendar for guild %s",c["guild_id"])
                continue
            try:
                await self.sync_board(c,upcoming)
            except Exception:
                log.exception("Discord raid view failed for guild %s",c["guild_id"])
            try:
                await self.sync_news(c,upcoming)
            except Exception:
                log.exception("Discord news failed for guild %s",c["guild_id"])
            try:
                await self.sync_reminders(c)
            except Exception:
                log.exception("Discord reminders failed for guild %s",c["guild_id"])
    @sync_loop.before_loop
    async def before_sync(self):
        await self.wait_until_ready()

if __name__=="__main__":
    if not TOKEN:raise SystemExit("DISCORD_BOT_TOKEN is required for the optional bot service")
    GuildsyncBot().run(TOKEN,log_handler=None)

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
from app import connect, STATUS
from discord_support import recipe_question, rank_recipes, stable_key, issue_link_code, unlink_discord
from recipes import search_recipes, refresh_catalog
from wow_assets import refresh_items
from characters import role_labels
from discord_visuals import class_token, character_name, class_map_for, provision_icons, loot_embed

logging.basicConfig(level=logging.INFO)
log=logging.getLogger("guildsync.discord")
TOKEN=os.environ.get("DISCORD_BOT_TOKEN","").strip()
BASE=os.environ.get("GUILDSYNC_PUBLIC_URL","https://guildsync.motrish.de").rstrip("/")
READ_CONTENT=os.environ.get("DISCORD_MESSAGE_CONTENT","0")=="1"
MENTIONS=discord.AllowedMentions.none()
intents=discord.Intents.none()
intents.guilds=True
intents.guild_messages=True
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
               EXISTS(SELECT 1 FROM disabled_modules m WHERE m.guild_id=g.id AND m.module='loot') AS loot_disabled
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
def roles(c):
    row=one("SELECT payload FROM ginvite_rosters WHERE guild_id=?",(c["guild_id"],))
    return {p["name"].casefold():p.get("role","") for p in json.loads(row["payload"])} if row else {}
def time_stamp(value,c):
    return int(dt.datetime.fromisoformat(value).replace(tzinfo=ZoneInfo(c["timezone"])).timestamp())
def plain(s,limit=250):
    # Avoid user-provided markdown, mentions and invisible controls.
    s="".join(ch for ch in str(s) if ord(ch)>=32)
    return discord.utils.escape_mentions(discord.utils.escape_markdown(s))[:limit]
def raid_embed(e,c,role_map,class_map=None,icons=None):
    class_map=class_map or {}
    icons=icons or {}
    title=plain(e["title"],240)
    embed=discord.Embed(title=title or "Gildenveranstaltung",url=BASE+"/guild/"+c["guild_id"],color=0xc6a568)
    embed.description="<t:"+str(time_stamp(e["startTime"],c))+":F>"
    if e.get("description"):embed.description+="\n"+plain(e["description"],350)
    if e.get("participantsComplete"):
        ps=e.get("participants",[])
        signed=[p for p in ps if p.get("status") in (1,3,6)]
        embed.add_field(name="Zusagen",value=f"{len(signed)} / {len(ps)} erfasste Charaktere",inline=False)
        if c["participant_names"]:
            groups={}
            for p in ps:
                label=STATUS.get(p.get("status"),"Unbekannt")
                role=" / ".join(role_labels(role_map.get(p["name"].casefold(),"")))
                token=class_token(p.get("classToken"),p.get("class"),p.get("className"),class_map.get(p["name"].casefold()))
                name=character_name(p["name"],token,icons)
                cls="" if token in icons else plain(p.get("className","") or token,35)
                suffix=" · ".join(x for x in (cls,role) if x)
                groups.setdefault(label,[]).append((p["name"].casefold(),name+(" · "+suffix if suffix else "")))
            for label,names in groups.items():
                # Stay comfortably inside Discord's field and aggregate limits.
                buf=[]; size=0
                for _,name in sorted(names):
                    if size+len(name)+2>420:break
                    buf.append(name);size+=len(name)+2
                if len(buf)<len(names):buf.append(f"… +{len(names)-len(buf)} weitere")
                embed.add_field(name=f"{label} ({len(names)})",value="\n".join(buf) or "–",inline=True)
        if e.get("participantsStale"):embed.set_footer(text="Teilnehmerdaten aus vorherigem Export · Nur Ansicht")
        else:embed.set_footer(text="Guildwatch · Nur Ansicht · Anmeldung in WoW")
    else:embed.set_footer(text="Teilnehmerliste nicht verfügbar · Nur Ansicht")
    return embed
def lookup(c,query):
    with connect() as db:
        native = db.execute("SELECT 1 FROM portal_config WHERE name='site_guild' AND value=?",
                            (c["guild_id"],)).fetchone()
        if native:
            from battlenet import cached_roster
            roster = cached_roster(db,c["guild_id"])
    if native:
        from armory_v2 import cached_guild_professions, search_guild_recipes
        profiles = cached_guild_professions(connect,c["realm"],roster)
        return rank_recipes(search_guild_recipes(profiles,q=query),query)

    crafters=[json.loads(r["payload"]) for r in rows("SELECT payload FROM ginvite_crafters WHERE guild_id=?",(c["guild_id"],))]
    if not crafters:return []
    refresh_catalog(connect)
    refresh_items(connect)
    catalog=[tuple(r[k] for k in ("spell","item","name","english","profession")) for r in rows("SELECT * FROM recipe_catalog")]
    items={r["id"]:r for r in rows("SELECT * FROM item_catalog")}
    all_recipes,_=search_recipes(crafters,catalog,items=items)
    return rank_recipes(all_recipes,query)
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
            status,code=await asyncio.to_thread(issue_link_code,connect,str(interaction.guild_id),str(interaction.user.id),interaction.user.name)
            messages={"unavailable":"Guildwatch ist auf diesem Discord-Server nicht aktiv.",
                      "linked":"Dein Discord-Konto ist bereits verknüpft. Trenne es zuerst, falls du wechseln möchtest.",
                      "cooldown":"Bitte warte 30 Sekunden, bevor du einen neuen Code erzeugst.",
                      "busy":"Zu viele offene Verknüpfungen. Versuche es später erneut."}
            message=messages.get(status,"")
            if status=="created":
                message=("Öffne in Guildwatch **Mein Account → Discord** und füge diesen einmaligen Code ein. "
                         "Er ist 10 Minuten gültig. Teile ihn mit niemandem.\n\n`"+code+"`")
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
        role_map=roles(c) if c["participant_names"] else {}
        class_map=class_map_for(one,c) if c["participant_names"] else {}
        for e in selected:
            latest=current_config(gid)
            if not active(latest) or any(latest[k]!=c[k] for k in ("server_id","raid_channel","participant_names")):return
            if one("SELECT 1 FROM hidden_events WHERE guild_id=? AND event_id=?",(gid,e["id"])):continue
            embed=raid_embed(e,c,role_map,class_map,self.class_icons)
            fingerprint=stable_key(embed.to_dict())
            p=one("SELECT * FROM discord_raid_posts WHERE guild_id=? AND event_id=?",(gid,e["id"]))
            unchanged=bool(p and p["channel_id"]==str(channel.id) and p["server_id"]==c["server_id"] and p["fingerprint"]==fingerprint)
            if unchanged and not verify:continue
            if p and (p["channel_id"]!=str(channel.id) or p["server_id"]!=c["server_id"]):continue
            msg=None
            if p:
                try:
                    existing=await channel.fetch_message(int(p["message_id"]))
                    if existing.author.id==self.user.id:
                        if unchanged:continue
                        msg=await existing.edit(embed=embed,allowed_mentions=MENTIONS)
                except discord.NotFound:pass
            if msg is None:msg=await channel.send(embed=embed,allowed_mentions=MENTIONS)
            write("INSERT INTO discord_raid_posts VALUES (?,?,?,?,?,?) ON CONFLICT(guild_id,event_id) DO UPDATE SET server_id=excluded.server_id,channel_id=excluded.channel_id,message_id=excluded.message_id,fingerprint=excluded.fingerprint",(gid,e["id"],c["server_id"],str(channel.id),str(msg.id),fingerprint))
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
    @sync_loop.before_loop
    async def before_sync(self):
        await self.wait_until_ready()

if __name__=="__main__":
    if not TOKEN:raise SystemExit("DISCORD_BOT_TOKEN is required for the optional bot service")
    GuildsyncBot().run(TOKEN,log_handler=None)

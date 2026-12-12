"""Discord class emojis and Forever loot tooltips; no guild-specific data leaves the bot."""
import asyncio
import io
import json
import logging
import time
from urllib.request import Request, urlopen

import discord
from PIL import Image, ImageDraw, ImageFont
from wow_assets import CLASS_ICONS, ICON_ROOT, QUALITY, SAFE, clean_tooltip

log = logging.getLogger("guildsync.discord.visuals")
ALIASES = {"KRIEGER":"WARRIOR","JÄGER":"HUNTER","SCHURKE":"ROGUE","PRIESTER":"PRIEST",
           "SCHAMANE":"SHAMAN","MAGIER":"MAGE","HEXENMEISTER":"WARLOCK","DRUIDE":"DRUID"}
COLORS = {"y":"#ffd100","g":"#1eff00","gr":"#9d9d9d","r":"#ff4040","b":"#71d5ff"}

# User-selected role emoji sources; IDs are public asset identifiers, not credentials.
ROLE_EMOJI_IDS={"H":898011741735235645,"T":878310168289505301,"R":592446395596931072,"M":734439523328720913}
ROLE_FALLBACK={"T":"🛡️","H":"💚","R":"🏹","M":"⚔️","D":"🎯"}

def role_icon(role,icons=None):
    return (icons or {}).get(role,ROLE_FALLBACK.get(role,"🎯"))

def component_emoji(value):
    return discord.PartialEmoji.from_str(value) if value.startswith("<") else value

def emoji_role(emoji_id,icons):
    return next((role for role,value in icons.items() if discord.PartialEmoji.from_str(value).id==emoji_id),None)

def fetch_role_icon(role):
    # Only the four explicitly configured public CDN assets are accepted.
    emoji_id=ROLE_EMOJI_IDS[role]
    url=f"https://cdn.discordapp.com/emojis/{emoji_id}.png?size=128"
    with urlopen(Request(url,headers={"User-Agent":"Guildwatch/0.4"}),timeout=4) as response:
        raw=response.read(256*1024+1)
    if len(raw)>256*1024:raise ValueError("Emoji image too large")
    with Image.open(io.BytesIO(raw)) as source:
        if source.format!="PNG" or not 1<=source.width<=512 or not 1<=source.height<=512:
            raise ValueError("Invalid role emoji image")
        image=source.convert("RGBA")
        image.thumbnail((128,128))
        out=io.BytesIO()
        image.save(out,format="PNG")
        return out.getvalue()

async def provision_role_icons(client,icons):
    if all(role in icons for role in ROLE_EMOJI_IDS):return
    try:
        emojis=await client.fetch_application_emojis()
    except discord.HTTPException:
        log.warning("Could not load role emojis",exc_info=True)
        return
    by_id={emoji.id:emoji for emoji in emojis}
    by_name={emoji.name:emoji for emoji in emojis}
    for role,source_id in ROLE_EMOJI_IDS.items():
        name="gw_role_"+role.lower()+"_"+str(source_id)
        try:
            emoji=by_id.get(source_id) or by_name.get(name)
            if emoji is None:
                raw=await asyncio.to_thread(fetch_role_icon,role)
                emoji=await client.create_application_emoji(name=name,image=raw)
            icons[role]=str(emoji)
        except (OSError,ValueError,discord.HTTPException):
            log.warning("Role emoji %s (%s) unavailable; using Unicode",role,source_id)

def class_token(*values):
    for value in values:
        key = str(value or "").strip().upper()
        key = ALIASES.get(key, key)
        if key in CLASS_ICONS:
            return key
    return ""

def safe_text(value, limit=150):
    value = "".join(c for c in str(value) if ord(c)>=32)[:limit]
    return discord.utils.escape_mentions(discord.utils.escape_markdown(value))

def character_name(name, token, icons, limit=80):
    icon = icons.get(token, "")
    return (icon+" " if icon else "") + safe_text(name, limit)

def class_map_for(one, config):
    roster = one("SELECT payload FROM bnet_rosters WHERE guild_id=? AND enabled=1 AND fetched>?",
                 (config["guild_id"],int(time.time())-7*86400))
    people = json.loads(roster["payload"]) if roster else []
    return {p["name"].casefold():class_token(p.get("classToken")) for p in people if p.get("name") and class_token(p.get("classToken"))}

def fetch_icon(name):
    if not SAFE.fullmatch(name):
        raise ValueError("Invalid icon name")
    with urlopen(Request(ICON_ROOT+name+".jpg",headers={"User-Agent":"Guildwatch/0.4"}),timeout=4) as response:
        raw = response.read(256*1024+1)
    if not (4<=len(raw)<=256*1024 and raw.startswith(b"\xff\xd8") and raw.endswith(b"\xff\xd9")):
        raise ValueError("Invalid icon image")
    return raw

async def provision_icons(client, icons, assets=None, prefix="wow_"):
    assets=CLASS_ICONS if assets is None else assets
    if all(key in icons for key in assets):
        return
    try:
        existing = {emoji.name:emoji for emoji in await client.fetch_application_emojis()}
    except discord.HTTPException:
        log.warning("Could not load application emojis",exc_info=True)
        return
    for token, asset in sorted(assets.items()):
        name = prefix+token.lower()
        try:
            emoji = existing.get(name)
            if emoji is None:
                raw = await asyncio.to_thread(fetch_icon, asset)
                emoji = await client.create_application_emoji(name=name,image=raw)
            icons[token] = str(emoji)
        except (OSError,ValueError,discord.HTTPException):
            log.warning("Could not provision class emoji %s",token,exc_info=True)

def get_tooltip(connect, item_id, item):
    fallback = dict(id=item_id,name=item["name"] if item else "Item #"+str(item_id),
                    quality=item["quality"] if item else 1,lines=[],notes=[])
    with connect() as db:
        cached = db.execute("SELECT fetched,payload FROM item_tooltips WHERE id=?",(item_id,)).fetchone()
    previous = json.loads(cached[1]) if cached else None
    now = int(time.time())
    if previous and now-cached[0]<(86400 if previous.get("lines") else 300):
        return previous
    try:
        url = f"https://umbralmarket.com/api/forever/v1/item/{item_id}/tooltip?loc=de"
        with urlopen(Request(url,headers={"User-Agent":"Guildwatch/0.4 tooltip","Accept":"application/json"}),timeout=5) as response:
            raw = response.read(256*1024+1)
        if len(raw)>256*1024:
            raise ValueError("Tooltip too large")
        result = clean_tooltip(json.loads(raw),item_id)
        if not result["lines"] and previous and previous.get("lines"):
            result = previous
    except (OSError,ValueError,TypeError,KeyError):
        result = previous or fallback
    # Cache only known catalog items, matching the website's allowlist.
    if item:
        with connect() as db:
            db.execute("INSERT INTO item_tooltips VALUES (?,?,?) ON CONFLICT(id) DO UPDATE SET fetched=excluded.fetched,payload=excluded.payload",(item_id,now,json.dumps(result,ensure_ascii=False)))
    return result

def render_tooltip(data, icon=None):
    """Render validated text only; wrap long lines and cap the image height."""
    font = ImageFont.load_default(size=18)
    heading = ImageFont.load_default(size=24)
    width = 460
    probe = ImageDraw.Draw(Image.new("RGB",(1,1)))
    def wrap(value, f, available):
        result = []
        for paragraph in str(value).splitlines() or [""]:
            line = ""
            for word in paragraph.split():
                if line and probe.textlength(line+" "+word,font=f)>available:
                    result.append(line)
                    line = ""
                while probe.textlength(word,font=f)>available:
                    cut = max(1,len(word)-1)
                    while cut>1 and probe.textlength(word[:cut],font=f)>available:
                        cut -= 1
                    result.append(word[:cut])
                    word = word[cut:]
                line = (line+" "+word).strip()
            result.append(line)
        return result
    quality = QUALITY.get(data.get("quality"),"#ffffff")
    title = wrap(data["name"],heading,width-100)
    header_height = max(66,30*len(title)+20)
    lines = []
    for row in data.get("lines",[])[:100]:
        value = row.get("t","")
        right = row.get("r","")
        if value.strip()==data["name"] and not right:
            continue
        if row.get("k")=="hr":
            lines.append(("", "#888888"))
            continue
        # Preserve left/right pairs without overlapping.
        text = value+("    "+right if right else "")
        lines.extend((part,COLORS.get(row.get("c"),"#f3f3f3")) for part in wrap(text,font,width-38))
    for note in data.get("notes",[]):
        lines.extend((part,"#9d9d9d") for part in wrap(note,font,width-38))
    if not lines:
        lines = [("Keine Tooltip-Daten verfügbar.","#9d9d9d")]
    if len(lines)>60:
        lines = lines[:59]+[("Weitere Details auf Wowhead …","#9d9d9d")]
    height = header_height+len(lines)*23+20
    image = Image.new("RGB",(width,height),"#080b19")
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((2,2,width-3,height-3),radius=8,outline="#80747e",width=2)
    draw.rounded_rectangle((6,6,width-7,height-7),radius=5,outline="#36303d",width=1)
    if icon:
        try:
            with Image.open(io.BytesIO(icon)) as source:
                image.paste(source.convert("RGB").resize((48,48)),(16,14))
            draw.rectangle((15,13,64,62),outline=quality,width=2)
        except (OSError,ValueError):
            pass
    for i, line in enumerate(title):
        draw.text((76,16+i*30),line,font=heading,fill=quality)
    y = header_height
    for line, color in lines:
        draw.text((18,y),line,font=font,fill=color)
        y += 23
    out = io.BytesIO()
    image.save(out,format="PNG")
    out.seek(0)
    return out

def loot_embed(connect, entry, item, classes, icons, base):
    item_id = int(entry["itemId"])
    data = get_tooltip(connect,item_id,item)
    token = class_token(entry.get("classToken"),classes.get(entry["character"].casefold()))
    recipient = character_name(entry["character"],token,icons,150)
    label = data["name"]
    url = f"https://www.wowhead.com/forever/de/item={item_id}"
    quality = QUALITY.get(data.get("quality"),"#ffffff")
    embed = discord.Embed(title=safe_text(label,240),url=url,color=int(quality[1:],16),
                          description=f"Erhalten von: {recipient}\n[Auf Wowhead ansehen]({url})")
    stats = []
    for row in data.get("lines",[]):
        text = " · ".join(x for x in (row.get("t",""),row.get("r","")) if x)
        if text and text != label:
            stats.append(safe_text(text,350))
    # Text remains available even if Attach Files is not granted.
    if stats:
        summary = "\n".join(stats)
        if len(summary)>1000:
            summary = summary[:970].rsplit("\n",1)[0]+"\nWeitere Details auf Wowhead"
        embed.add_field(name="Gegenstand",value=summary,inline=False)
    icon = None
    if item and item["icon"] and SAFE.fullmatch(item["icon"]):
        embed.set_thumbnail(url=base+"/assets/wow/"+item["icon"]+".jpg")
        try:
            icon = fetch_icon(item["icon"])
        except (OSError,ValueError):
            pass
    try:
        image = render_tooltip(data,icon)
        attachment = discord.File(image,filename="wow-tooltip.png",description=label[:100])
        embed.set_image(url="attachment://wow-tooltip.png")
        return embed, attachment
    except (OSError,ValueError):
        log.warning("Could not render loot tooltip %s",item_id,exc_info=True)
        return embed,None

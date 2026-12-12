import re
import hashlib
import json
import unicodedata
from difflib import SequenceMatcher

SCHEMA="""
CREATE TABLE IF NOT EXISTS discord_config (
 guild_id TEXT PRIMARY KEY REFERENCES guilds(id),
 server_id TEXT NOT NULL UNIQUE,
 news_channel TEXT NOT NULL DEFAULT '',
 raid_channel TEXT NOT NULL DEFAULT '',
 recipe_channel TEXT NOT NULL DEFAULT '',
 enabled INTEGER NOT NULL DEFAULT 0,
 event_news INTEGER NOT NULL DEFAULT 0,
 loot_news INTEGER NOT NULL DEFAULT 0,
 participant_names INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS discord_seen (
 guild_id TEXT NOT NULL REFERENCES guilds(id),
 kind TEXT NOT NULL, channel TEXT NOT NULL, event_key TEXT NOT NULL,
 PRIMARY KEY(guild_id,kind,channel,event_key)
);
CREATE TABLE IF NOT EXISTS discord_baseline (
 guild_id TEXT NOT NULL REFERENCES guilds(id),
 kind TEXT NOT NULL, channel TEXT NOT NULL,
 PRIMARY KEY(guild_id,kind,channel)
);
CREATE TABLE IF NOT EXISTS discord_raid_posts (
 guild_id TEXT NOT NULL REFERENCES guilds(id),
 event_id TEXT NOT NULL, server_id TEXT NOT NULL, channel_id TEXT NOT NULL,
 message_id TEXT NOT NULL, fingerprint TEXT NOT NULL,
 PRIMARY KEY(guild_id,event_id)
);
"""
def snowflake(value, optional=True):
    return isinstance(value,str) and ((optional and value=="") or bool(re.fullmatch(r"[1-9][0-9]{16,19}",value)) and int(value)<2**64)

def normalized(s):
    s=unicodedata.normalize("NFKC",s.casefold()).replace("ä","ae").replace("ö","oe").replace("ü","ue")
    return " ".join(re.findall(r"\w+",s))

def recipe_question(message):
    m=re.match(r"^\s*(?:hey\s+|hallo\s+)?(?:wer\s+kann\s+|wer\s+stellt\s+|wer\s+craftet\s+|who\s+can\s+)(.{2,160}?)\s*[?!.]*\s*$",message,re.I)
    if not m:return None
    q=re.sub(r"\s+(?:herstellen|her|machen|craften|craft)\s*$","",m.group(1),flags=re.I).strip()
    return q if len(q)>=2 else None

def rank_recipes(recipes,query,limit=5):
    q=normalized(query)
    if not q:return []
    results=[]
    for r in recipes:
        names=[normalized(str(r.get(k,""))) for k in ("name","english","itemName","itemEnglish")]
        ids={str(r.get("spellId")),str(r.get("itemId"))}
        if q.isdecimal():
            score=1 if q in ids else 0
        else:
            score=max([1 if q==n else .94 if q in n and len(q)>=3 else SequenceMatcher(None,q,n).ratio()*.9 for n in names if n] or [0])
        if score>=.72:results.append((score,r))
    results.sort(key=lambda t:(-t[0],-len(t[1]["crafters"]),t[1]["name"].casefold()))
    return [r for _,r in results[:limit]]

def stable_key(value):
    return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()).hexdigest()

"""Same-origin, signed, bounded image cache. No upstream redirects reach the browser."""
import base64
import hashlib
import hmac
import io
import os
import re
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler
from flask import Response, current_app, send_file, url_for
from PIL import Image, UnidentifiedImageError
from auctionhouse.item_visuals import safe_icon_url

MAX_DOWNLOAD=8*1024*1024
MAX_IMAGE=12*1024*1024
CACHE_LIMIT=512*1024*1024
CACHE_FILES=12000
_lock=threading.Lock()
_failed={}
_last_trim=0

# Exact, independently identified Forever client artwork. Do not allow arbitrary
# paths or third-party hosts. No credentials or character data are sent here.
FOREVER_STAFF_ART="https://assets.wow-forever.gg/icons/7957679.png"
FOREVER_HOPE_ART="https://assets.wow-forever.gg/icons/4279015.png"
FOREVER_HEXXED_ART="https://assets.wow-forever.gg/icons/5931420.png"
FOREVER_COMMUNE_ART="https://assets.wow-forever.gg/icons/1408837.png"
VERIFIED_FOREVER_ART=frozenset((FOREVER_STAFF_ART,FOREVER_HOPE_ART,FOREVER_HEXXED_ART,FOREVER_COMMUNE_ART))

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):return None
_opener=build_opener(NoRedirect())

def allowed_source(url):
    if not isinstance(url,str) or not 1<=len(url)<=512:return False
    if any(ord(c)<33 or ord(c)>126 for c in url):return False
    try:p=urlsplit(url)
    except ValueError:return False
    if p.scheme!="https" or p.fragment:return False
    if url in VERIFIED_FOREVER_ART:return True
    if p.netloc=="wow.zamimg.com" and not p.query:
        return bool(re.fullmatch(r"/images/wow/(?:icons/large/[a-z0-9_]{1,100}|talents/backgrounds/classic/[0-9]{1,4})\.jpg",p.path))
    if safe_icon_url(url):return True
    if p.netloc=="render.worldofwarcraft.com" and not p.query:
        return bool(re.fullmatch(r"/forever-(?:eu|us)/character/[0-9]{1,20}/[0-9]{1,20}-(?:avatar|avatar-sd|inset|main|main-raw|main-sd-raw)\.(?:png|jpg|jpeg|webp)",p.path))
    if p.netloc=="cdn.discordapp.com" and p.query in ("","size=64","size=128"):
        return bool(re.fullmatch(r"/(?:emojis/[0-9]{17,20}|avatars/[0-9]{17,20}/(?:a_)?[0-9a-f]{32})\.png",p.path))
    return False

def signature(app,token):
    secret=app.secret_key.encode() if isinstance(app.secret_key,str) else app.secret_key
    return hmac.new(secret,("local-asset-v1:"+token).encode(),hashlib.sha256).hexdigest()

def ah_icon_pair(url,alternate):
    # Only a named texture plus an independently validated Blizzard icon.
    # In particular, never accept a profile avatar or arbitrary URL as a pair.
    return (allowed_source(url) and url.startswith("https://wow.zamimg.com/images/wow/icons/large/")
            and bool(safe_icon_url(alternate)))


def local_asset_url(url,alternate=None):
    if not allowed_source(url):return ""
    if ah_icon_pair(url,alternate):
        url=url+"\n"+alternate
    token=base64.urlsafe_b64encode(url.encode()).decode().rstrip("=")
    return url_for("local_image",token=token,sig=signature(current_app,token))

def role_asset_url(emoji_id):
    return local_asset_url(f"https://cdn.discordapp.com/emojis/{emoji_id}.png?size=64")

def discord_avatar_url(discord_id,avatar):
    return local_asset_url(f"https://cdn.discordapp.com/avatars/{discord_id}/{avatar}.png?size=64")

def fetch_image(url):
    if not allowed_source(url):raise ValueError("Invalid asset source")
    with _opener.open(Request(url,headers={"User-Agent":"Guildwatch asset cache","Accept":"image/png,image/jpeg,image/webp"}),timeout=4) as response:
        raw=response.read(MAX_DOWNLOAD+1)
    if len(raw)>MAX_DOWNLOAD:raise ValueError("Asset too large")
    with Image.open(io.BytesIO(raw)) as image:
        if image.format not in ("PNG","JPEG","WEBP") or not 1<=image.width<=4096 or not 1<=image.height<=4096 or image.width*image.height>12000000:
            raise ValueError("Invalid image")
        image.load()
        # Strip upstream metadata and active content; only decoded raster pixels leave this server.
        converted=image.convert("RGBA" if "A" in image.getbands() or "transparency" in image.info else "RGB")
        output=io.BytesIO()
        converted.save(output,format="PNG")
        result=output.getvalue()
    if len(result)>MAX_IMAGE:raise ValueError("Decoded image too large")
    return result

def cache_dir():
    return Path(os.environ.get("GUILDWATCH_ASSET_DIR","/data"))/"web-assets"

def trim_cache(cache):
    global _last_trim
    now=time.monotonic()
    if now-_last_trim<60:return
    _last_trim=now
    files=[]
    for path in cache.glob("*.png"):
        try:
            stat=path.stat()
            files.append((stat.st_mtime,stat.st_size,path))
        except OSError:continue
    size=sum(x[1] for x in files)
    count=len(files)
    for _,length,path in sorted(files):
        if size<=CACHE_LIMIT and count<=CACHE_FILES:return
        try:path.unlink()
        except OSError:continue
        size-=length;count-=1

def unavailable(app,url):
    # Full-size character and talent artwork must never display a stretched
    # question-mark icon. The page already provides a render fallback or a
    # plain background color/gradient when the actual artwork is unavailable.
    if ("/character/" in url and url.startswith("https://render.worldofwarcraft.com/")) or url.startswith("https://wow.zamimg.com/images/wow/talents/backgrounds/classic/"):
        return Response(status=404,headers={"X-Guildwatch-Asset":"fallback"})
    response=app.send_static_file("icon-fallback.svg")
    response.headers["X-Guildwatch-Asset"]="fallback"
    return response

def named_icon_sources(name):
    """Same original texture on two existing approved image hosts."""
    if not isinstance(name,str) or not re.fullmatch(r"[a-z0-9_]{1,100}",name) or name=="inv_misc_questionmark":
        return ()
    return ("https://wow.zamimg.com/images/wow/icons/large/"+name+".jpg",
            "https://render.worldofwarcraft.com/forever/icons/56/"+name+".jpg")

def serve_candidates(app,urls,legacy=None):
    """Prefer available cached originals; try at most four approved sources."""
    candidates=list(dict.fromkeys(u for u in urls if allowed_source(u)))[:4]
    for allow_fetch in (False,True):
        for index,url in enumerate(candidates):
            result=serve_image(app,url,legacy=legacy if index==0 else None,
                               fallback=False,allow_fetch=allow_fetch,allow_stale=allow_fetch)
            if result is not None:return result
    return unavailable(app,candidates[0] if candidates else "")

def serve_image(app,url,legacy=None,*,fallback=True,allow_fetch=True,allow_stale=True):
    if not allowed_source(url):return Response(status=404) if fallback else None
    cache=cache_dir()
    key=hashlib.sha256(url.encode()).hexdigest()
    file=cache/(key+".png")
    ttl=86400 if "/character/" in url or "/avatars/" in url else 30*86400
    def fresh():
        try:return time.time()-file.stat().st_mtime<ttl
        except OSError:return False
    def cached():
        try:return send_file(file,mimetype="image/png",max_age=3600)
        except OSError:return None
    if fresh():
        result=cached()
        if result is not None:return result
    if legacy is not None and legacy.is_file():
        try:return send_file(legacy,mimetype="image/jpeg",max_age=86400)
        except OSError:pass
    if allow_fetch and not app.testing and time.monotonic()>=_failed.get(key,0) and _lock.acquire(timeout=1):
        try:
            if not fresh() and time.monotonic()>=_failed.get(key,0):
                try:
                    raw=fetch_image(url)
                    cache.mkdir(parents=True,exist_ok=True)
                    temp=None
                    try:
                        with tempfile.NamedTemporaryFile(dir=cache,delete=False) as t:
                            temp=t.name;t.write(raw)
                        os.replace(temp,file)
                    finally:
                        if temp and os.path.exists(temp):os.unlink(temp)
                    _failed.pop(key,None)
                    trim_cache(cache)
                except (OSError,ValueError,UnidentifiedImageError,Image.DecompressionBombError):
                    if len(_failed)>=2048:_failed.clear()
                    _failed[key]=time.monotonic()+300
        finally:_lock.release()
    result=cached() if allow_stale or fresh() else None
    return result if result is not None else unavailable(app,url) if fallback else None

def purge_discord_avatar(discord_id, avatar):
    # Best-effort exact cache keys only. Authorization below prevents a
    # deleted profile's old signed avatar URL from fetching the image again.
    for suffix in ("", "?size=64", "?size=128"):
        url=f"https://cdn.discordapp.com/avatars/{discord_id}/{avatar}.png"+suffix
        try:
            (cache_dir()/(hashlib.sha256(url.encode()).hexdigest()+".png")).unlink(missing_ok=True)
        except OSError:
            current_app.logger.warning("Discord avatar cache cleanup failed")

def install_local_assets(app,connect):
    app.add_template_filter(local_asset_url,"local_asset")
    app.jinja_env.globals.update(role_asset_url=role_asset_url,discord_avatar_url=discord_avatar_url)
    @app.get("/assets/local/<token>/<sig>")
    def local_image(token,sig):
        if len(token)>1400 or not re.fullmatch(r"[A-Za-z0-9_-]+",token) or not re.fullmatch(r"[0-9a-f]{64}",sig) or not hmac.compare_digest(sig,signature(app,token)):
            return Response(status=404)
        try:url=base64.urlsafe_b64decode(token+"="*(-len(token)%4)).decode("ascii")
        except (ValueError,UnicodeError):return Response(status=404)
        if "\n" in url:
            parts=url.split("\n")
            if len(parts)!=2 or not ah_icon_pair(*parts):return Response(status=404)
            primary,alternate=parts
            name=urlsplit(primary).path.rsplit("/",1)[1][:-4]
            return serve_candidates(app,(primary,alternate,*named_icon_sources(name)))
        if len(url)>512:return Response(status=404)
        if url.startswith("https://cdn.discordapp.com/avatars/"):
            match=re.fullmatch(r"/avatars/([0-9]{17,20})/((?:a_)?[0-9a-f]{32})\.png",urlsplit(url).path)
            if not match or not allowed_source(url):
                return Response(status=404)
            with connect() as db:
                if not db.execute("SELECT 1 FROM discord_oauth_profiles WHERE discord_id=%s AND avatar=%s",match.groups()).fetchone():
                    return Response(status=404)
            result=serve_image(app,url)
            result.headers["Cache-Control"]="private, no-store"
            return result
        # Signed named texture URLs (including talent and tooltip art) use the
        # same bounded alternate-CDN policy as the public named icon route.
        if allowed_source(url):
            match=re.fullmatch(r"/(?:images/wow/icons/large|(?:(?:forever(?:-(?:eu|us))?|eu|us)/)?icons/(?:18|36|56|64|128))/([a-z0-9_]{1,100})\.(?:jpg|jpeg|png|webp)",urlsplit(url).path)
            if match and not match[1].isdecimal():
                return serve_candidates(app,(url,*named_icon_sources(match[1])))
        return serve_image(app,url)

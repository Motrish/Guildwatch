"""Optional cache-aside for public, versioned item metadata only.

No account, guild, permission, session, signup or secret data may be cached.
Catalogue generations change in the transaction that updates public item metadata.
"""
import hashlib
import hmac
import json
import os
import re
import secrets
from database import begin_consistent_read, execute_portable
from threading import Lock
from urllib.parse import urlsplit

MAX_ENTRY = 4096
TOKEN = re.compile(r"[A-Za-z0-9_-]{1,80}\Z")
ICON = re.compile(r"[a-z0-9_]{1,100}\Z")
FIELDS = frozenset(("id","name","icon","quality"))


def validate(value, item):
    if not isinstance(value, dict) or set(value)!=FIELDS:
        raise ValueError("Invalid public metadata fields")
    if type(value["id"]) is not int or value["id"]!=item:
        raise ValueError("Invalid item ID")
    name, icon, quality = value["name"], value["icon"], value["quality"]
    if not isinstance(name,str) or not 1<=len(name)<=300 or any(ord(c)<32 for c in name):
        raise ValueError("Invalid item name")
    if not isinstance(icon,str) or not ICON.fullmatch(icon):
        raise ValueError("Invalid item icon")
    if type(quality) is not int or not 0<=quality<=7:
        raise ValueError("Invalid item quality")
    return dict(value)


class PublicItemCache:
    def __init__(self, client=None, *, namespace="disabled", signing_key=None, ttl=300):
        if not TOKEN.fullmatch(namespace) or type(ttl) is not int or not 1<=ttl<=3600:
            raise ValueError("Invalid public cache configuration")
        if client is not None and (not isinstance(signing_key,bytes) or len(signing_key)<32):
            raise ValueError("Separate cache signing key required")
        self.client, self.namespace, self.signing_key, self.ttl = client, namespace, signing_key, ttl
        self._lock = Lock()
        self._counts = {"hits":0,"misses":0,"errors":0,"invalid":0}

    def _count(self, field):
        with self._lock:
            self._counts[field] += 1

    def metrics(self):
        with self._lock:
            result = dict(self._counts)
        total = result["hits"]+result["misses"]
        result["hit_rate"] = result["hits"]/total if total else 0
        return result

    def key(self,item,locale,generation):
        if type(item) is not int or not 1<=item<=2147483647 or locale not in ("de","en"):
            raise ValueError("Invalid public item scope")
        if not isinstance(generation,str) or not TOKEN.fullmatch(generation):
            return None
        return f"guildwatch:public-item:v1:{self.namespace}:{generation}:{locale}:{item}"

    def _signature(self,key,payload):
        return hmac.digest(self.signing_key,key.encode("ascii")+b"\x00"+payload,"sha256")

    def _decode(self,key,item,raw):
        if not isinstance(raw,bytes) or not 32<len(raw)<=MAX_ENTRY:
            raise ValueError("Invalid cached envelope")
        sig,payload = raw[:32],raw[32:]
        if not hmac.compare_digest(sig,self._signature(key,payload)):
            raise ValueError("Invalid cached signature")
        return validate(json.loads(payload),item)

    def lookup(self,item,locale,generation,load):
        """load is the authoritative DB reader, scoped to this item and locale.

        The generation must come from committed catalog state. No generation
        means bypass, and no caching of absent entries. DB errors propagate.
        """
        key = self.key(item,locale,generation)
        available = self.client is not None and key is not None
        if available:
            try:
                raw = self.client.get(key)
            except Exception:
                self._count("errors")
                available = False
            else:
                if raw is not None:
                    try:
                        result = self._decode(key,item,raw)
                    except (ValueError,TypeError,UnicodeError):
                        self._count("invalid")
                    else:
                        self._count("hits")
                        return result
        self._count("misses")
        result = load()
        if result is None:
            return None
        result = validate(result,item)
        if available:
            payload = json.dumps(result,ensure_ascii=True,separators=(",",":"),sort_keys=True).encode("ascii")
            envelope = self._signature(key,payload)+payload
            if len(envelope)<=MAX_ENTRY:
                try:
                    self.client.set(key,envelope,ex=self.ttl)
                except Exception:
                    self._count("errors")
        return result


def redis_client(url):
    # URL query arguments could override timeout and TLS settings.
    parsed = urlsplit(url)
    if parsed.scheme not in ("redis","rediss") or not parsed.hostname or parsed.query or parsed.fragment:
        raise ValueError("Invalid public cache endpoint")
    import redis
    from redis.retry import Retry
    from redis.backoff import NoBackoff
    return redis.Redis.from_url(url,decode_responses=False,socket_connect_timeout=.2,
                                socket_timeout=.2,retry=Retry(NoBackoff(),0),
                                max_connections=4,protocol=2,health_check_interval=0)


def from_environment(environ=None):
    env = os.environ if environ is None else environ
    if env.get("GUILDWATCH_PUBLIC_CACHE")!="1":
        return PublicItemCache()
    namespace = env.get("GUILDWATCH_CACHE_NAMESPACE","")
    raw = env.get("GUILDWATCH_CACHE_SIGNING_KEY","")
    if not TOKEN.fullmatch(namespace) or not re.fullmatch(r"[0-9a-fA-F]{64}",raw):
        raise ValueError("Invalid public cache namespace or signing key")
    client = redis_client(env.get("GUILDWATCH_CACHE_URL",""))
    return PublicItemCache(client,namespace=namespace,signing_key=bytes.fromhex(raw))


GENERATION = "item_catalog_generation"


def advance_item_generation(db):
    execute_portable(db, """
        INSERT INTO portal_config VALUES (?,?)
        ON CONFLICT(name) DO UPDATE SET value=excluded.value
    """, (GENERATION, secrets.token_urlsafe(18)))


def item_generation(db):
    row = execute_portable(db, "SELECT value FROM portal_config WHERE name=?", (GENERATION,)).fetchone()
    return row[0] if row else None


def read_item_metadata(db, item_id, locale):
    name = "COALESCE(NULLIF(english,''),name)" if locale == "en" else "name"
    row = execute_portable(db, f"SELECT {name},icon,quality FROM item_catalog WHERE id=?", (item_id,)).fetchone()
    return dict(zip(("id", "name", "icon", "quality"), (item_id, *row))) if row else None


class CatalogGenerationChanged(Exception):
    pass


def lookup_item_metadata(connect, cache, item_id, locale, generation):
    def load():
        with connect() as db:
            begin_consistent_read(db)
            if item_generation(db) != generation:
                raise CatalogGenerationChanged
            return read_item_metadata(db, item_id, locale)

    try:
        return cache.lookup(item_id, locale, generation, load)
    except (CatalogGenerationChanged, ValueError):
        with connect() as db:
            return read_item_metadata(db, item_id, locale)

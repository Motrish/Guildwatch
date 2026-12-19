"""Forever community-documented endpoint adapter; verify house identity before capture."""
import base64
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urlencode
import time
from .http import json_request, TransportError
from .statistics import normalize
from .item_visuals import safe_icon_url,tooltip_metadata

class Blizzard:
    def __init__(self, settings):
        self.s=settings
        self.token=None
        self.expires=0
        self.validated=False
        self.item_media_status=None

    def authenticate(self):
        self.s.require_active()
        if not self.s.blizzard_id or not self.s.blizzard_secret:
            raise TransportError("Blizzard credentials not configured")
        if self.token and time.monotonic()<self.expires:
            return
        credentials=base64.b64encode(f"{self.s.blizzard_id}:{self.s.blizzard_secret}".encode()).decode()
        data,_=json_request("https://oauth.battle.net/token",headers={"Authorization":"Basic "+credentials,"Content-Type":"application/x-www-form-urlencoded"},data=b"grant_type=client_credentials",limit=65536)
        if not isinstance(data.get("access_token"),str):
            raise TransportError("Missing Blizzard token")
        self.token=data["access_token"]
        self.expires=time.monotonic()+max(30,int(data.get("expires_in",3600))-60)

    def get(self,path,namespace="dynamic",locale=None):
        self.authenticate()
        query=urlencode({"namespace":f"{namespace}-forever-{self.s.region}","locale":locale or ("en_GB" if self.s.region=="eu" else "en_US")})
        try:
            self.s.require_active()
            return json_request(f"https://{self.s.region}.api.blizzard.com{path}?{query}",headers={"Authorization":"Bearer "+self.token})
        except TransportError as exc:
            if str(exc)=="Upstream HTTP 401":
                self.token=None
            raise

    def item_name(self,item_id,locale):
        try:
            doc,_=self.get(f"/data/wow/item/{item_id}",namespace="static",locale=locale)
        except TransportError as exc:
            if str(exc)=="Upstream HTTP 404":
                return None
            raise
        if not isinstance(doc,dict) or doc.get("id")!=item_id:
            raise TransportError("Unexpected item metadata response")
        name=doc.get("name")
        if isinstance(name,dict):
            name=name.get(locale)
        if name is None:
            return None
        if not isinstance(name,str) or not name.strip() or len(name)>250:
            raise TransportError("Invalid localized item name")
        return name.strip()

    def item_visual(self,item_id,locale):
        # Resolve the original game icon by ID, never by a guessed filename.
        # Only bounded reason codes are exposed to the isolated QA report.
        self.item_media_status=None
        try:
            doc,_=self.get(f"/data/wow/item/{item_id}",namespace="static",locale=locale)
        except TransportError as exc:
            if str(exc)=="Upstream HTTP 404":
                self.item_media_status="item_not_found"
                return None,None
            raise
        if not isinstance(doc,dict) or doc.get("id")!=item_id:
            raise TransportError("Unexpected item metadata response")
        tooltip=tooltip_metadata(doc,locale)
        try:
            media,_=self.get(f"/data/wow/media/item/{item_id}",namespace="static",locale=locale)
        except TransportError as exc:
            if str(exc)=="Upstream HTTP 404":
                self.item_media_status="media_not_found"
                return None,tooltip
            raise
        if not isinstance(media,dict) or media.get("id")!=item_id:
            raise TransportError("Unexpected item media response")
        assets=media.get("assets",[])
        if not isinstance(assets,list): raise TransportError("Invalid item media response")
        icons=[a.get("value") for a in assets if isinstance(a,dict) and a.get("key")=="icon"]
        icon=next((url for value in icons if (url:=safe_icon_url(value))),None)
        self.item_media_status="validated" if icon else "icon_rejected" if icons else "icon_missing"
        return icon,tooltip

    def fetch(self, tracked):
        base=f"/data/wow/ruleset/{self.s.ruleset}/auctions"
        if not self.validated:
            doc,_=self.get(base+"/")
            houses=doc.get("auctions")
            if not isinstance(houses,list):
                raise TransportError("Auction index missing house list")
            matches=[x for x in houses if x.get("id")==self.s.house]
            if len(matches)!=1 or self.s.faction not in str(matches[0].get("name","")).lower():
                raise TransportError("Configured house/faction not found in Forever index")
            self.validated=True
        regular,h1=self.get(f"{base}/{self.s.house}")
        commodities,h2=self.get(f"{base}/{self.s.house}/commodities")
        for document in (regular,commodities):
            if "id" in document and document["id"]!=self.s.house:
                raise TransportError("Unexpected auction house response")
        offers=normalize(regular,commodities,tracked)
        dates=[]
        for headers in (h1,h2):
            try:
                stamp=parsedate_to_datetime(headers["Last-Modified"])
                if stamp.tzinfo is None:
                    dates.append(None)
                else:
                    stamp=stamp.astimezone(timezone.utc)
                    if stamp>datetime.now(timezone.utc)+timedelta(minutes=5):
                        raise TransportError("Invalid future source timestamp")
                    dates.append(stamp)
            except (TypeError,ValueError,KeyError,AttributeError):
                dates.append(None)
        # Only claim upstream freshness when both resources publish dates.
        return offers, min(dates) if all(dates) else None

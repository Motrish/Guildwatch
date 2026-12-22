"""Bounded HTTP transport. Refuse redirects, never log credentials or bodies."""
import json
from urllib.request import build_opener, HTTPRedirectHandler, Request
from urllib.error import HTTPError, URLError

class TransportError(RuntimeError):
    pass


class BlizzardBudgetDeferred(TransportError):
    """Local shared quota exhausted; no upstream request was made for this reservation."""

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None

def request(url, *, headers=None, data=None, limit=64*1024*1024, timeout=30):
    values = {"User-Agent":"AuctionHouseRaidWatch/0.1 (operator-hosted market research)", "Accept-Encoding":"identity"}
    values.update(headers or {})
    req = Request(url, headers=values, data=data)
    try:
        with build_opener(NoRedirect()).open(req, timeout=timeout) as response:
            payload = response.read(limit+1)
            if len(payload)>limit:
                raise TransportError("Response exceeds configured limit")
            return payload, response.headers
    except HTTPError as exc:
        raise TransportError(f"Upstream HTTP {exc.code}") from None
    except (URLError, TimeoutError, OSError):
        raise TransportError("Upstream connection failed") from None

def json_request(url, **kwargs):
    payload, headers = request(url, **kwargs)
    try:
        return json.loads(payload), headers
    except (ValueError, UnicodeError):
        raise TransportError("Invalid upstream JSON") from None

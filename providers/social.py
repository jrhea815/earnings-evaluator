"""StockTwits and Reddit posts for the Money vs. Mood page. Each source fails on its own with a DataError.

StockTwits: public symbol stream (last ~30 messages), no key.
Reddit: anonymous JSON is blocked (HTTP 403), so it needs app-only OAuth with your own app's client id and secret
(REDDIT_CLIENT_ID / REDDIT_CLIENT_SECRET secrets): POST www.reddit.com/api/v1/access_token with
grant_type=client_credentials and HTTP Basic auth, then call oauth.reddit.com with the bearer token (valid one hour).
"""
from __future__ import annotations

import re
import time

import pandas as pd
import requests

from providers.base import DataError

UA = "earnings-evaluator/1.0 (personal research tool)"
SUBS = "wallstreetbets+stocks+options+investing"
_token: dict = {}


def _get(url, **kw):
    try:
        r = requests.get(url, timeout=12, **kw)
    except requests.RequestException as e:
        raise DataError(f"{type(e).__name__} reaching {url.split('/')[2]}") from e
    if r.status_code != 200:
        raise DataError(f"HTTP {r.status_code} from {url.split('/')[2]}")
    try:
        return r.json()
    except ValueError as e:
        raise DataError(f"{url.split('/')[2]} did not return JSON") from e


def stocktwits(sym: str) -> list[dict]:
    data = _get(f"https://api.stocktwits.com/api/2/streams/symbol/{sym.upper()}.json", headers={"User-Agent": UA})
    out = []
    for m in data.get("messages", []):
        tag = ((m.get("entities") or {}).get("sentiment") or {}).get("basic")
        out.append({"source": "stocktwits", "when": (m.get("created_at") or "")[:16].replace("T", " "),
                    "text": m.get("body", ""), "tag": tag or ""})
    return out


def _reddit_token(client_id: str, secret: str) -> str:
    if _token.get("value") and _token.get("expires", 0) > time.time() + 60:
        return _token["value"]
    try:
        r = requests.post("https://www.reddit.com/api/v1/access_token", auth=(client_id, secret),
                          data={"grant_type": "client_credentials"}, headers={"User-Agent": UA}, timeout=12)
    except requests.RequestException as e:
        raise DataError(f"{type(e).__name__} reaching Reddit") from e
    if r.status_code != 200 or "access_token" not in r.text:
        raise DataError(f"Reddit sign-in failed (HTTP {r.status_code}); check REDDIT_CLIENT_ID / REDDIT_CLIENT_SECRET")
    j = r.json()
    _token.update(value=j["access_token"], expires=time.time() + float(j.get("expires_in", 3600)))
    return _token["value"]


def reddit(sym: str, client_id: str | None, secret: str | None) -> list[dict]:
    if not client_id or not secret:
        raise DataError("Reddit blocks anonymous requests. Add REDDIT_CLIENT_ID and REDDIT_CLIENT_SECRET secrets "
                        "(a free Reddit 'script' app) to turn this source on.")
    tok = _reddit_token(client_id, secret)
    data = _get(f"https://oauth.reddit.com/r/{SUBS}/search",
                headers={"User-Agent": UA, "Authorization": f"bearer {tok}"},
                params={"q": f"{sym} OR ${sym}", "restrict_sr": 1, "sort": "new", "t": "week", "limit": 50})
    out = []
    for c in data.get("data", {}).get("children", []):
        d = c["data"]
        text = f"{d.get('title', '')} {d.get('selftext', '')[:300]}"
        if not re.search(rf"\b\$?{re.escape(sym)}\b", text, re.I):
            continue
        out.append({"source": f"r/{d.get('subreddit', '')}",
                    "when": pd.to_datetime(d.get("created_utc", 0), unit="s").strftime("%Y-%m-%d %H:%M"),
                    "text": d.get("title", ""), "tag": f"{d.get('score', 0)} upvotes"})
    return out

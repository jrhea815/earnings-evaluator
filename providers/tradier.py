"""Tradier market data (optional second source, used when a TRADIER_TOKEN secret exists).

Per Tradier's docs (docs.tradier.com/brokerage-api): Bearer token auth; production https://api.tradier.com/v1,
sandbox https://sandbox.tradier.com/v1 (delayed data); 120 market-data requests/min in production, 60 in sandbox;
an over-limit reply is HTTP 400 "Quota Violation"; a list with one item can come back as a bare object.
Tradier's Greeks are not used: IV and Greeks are computed by core.pricing for every provider.
Licensing note from the same docs: market data is meant for Tradier brokerage customers.
"""
from __future__ import annotations

import pandas as pd
import requests

from core.earnings import normalize_prices
from providers.base import DataError, MarketData, normalize_chain
from providers.http import retry, throttle, ttl_cache

PROD, SANDBOX = "https://api.tradier.com/v1", "https://sandbox.tradier.com/v1"


def as_list(x) -> list:
    """Tradier returns a bare object when a list has one item."""
    if x is None:
        return []
    return x if isinstance(x, list) else [x]


class TradierData(MarketData):
    def __init__(self, token: str, sandbox: bool = True):
        self.token, self.sandbox = token, sandbox
        self.base = SANDBOX if sandbox else PROD
        self.name = "Tradier sandbox (15-min delayed)" if sandbox else "Tradier"
        self._interval = 1.05 if sandbox else 0.55       # stay under 60 / 120 requests a minute

    def _get(self, path: str, **params) -> dict:
        def go():
            throttle("tradier", self._interval)
            r = requests.get(f"{self.base}{path}", params=params, timeout=15,
                             headers={"Authorization": f"Bearer {self.token}", "Accept": "application/json"})
            if r.status_code == 400 and "Quota Violation" in r.text:
                raise RuntimeError("Tradier rate limit reached")
            if r.status_code == 401:
                raise PermissionError("Tradier rejected the token")
            r.raise_for_status()
            return r.json() or {}
        try:
            return retry(go, attempts=3, base_delay=2.0, give_up_on=(PermissionError,))
        except Exception as exc:
            raise DataError(f"Tradier {path} failed ({type(exc).__name__}: {str(exc)[:100]})") from exc

    @ttl_cache(900)
    def expirations(self, ticker):
        j = self._get("/markets/options/expirations", symbol=ticker)
        exps = [e if isinstance(e, str) else e.get("date") for e in
                as_list(((j.get("expirations") or {}).get("date") or (j.get("expirations") or {}).get("expiration")))]
        exps = sorted(e for e in exps if e)
        if not exps:
            raise DataError(f"No listed options for {ticker} on Tradier")
        return exps

    @ttl_cache(300)
    def chain(self, ticker, expiry):
        j = self._get("/markets/options/chains", symbol=ticker, expiration=expiry, greeks="false")
        opts = pd.DataFrame(as_list((j.get("options") or {}).get("option")))
        if opts.empty:
            raise DataError(f"Empty Tradier chain for {ticker} {expiry}")
        opts = opts.rename(columns={"last": "lastPrice", "open_interest": "openInterest"})
        calls = normalize_chain(opts[opts["option_type"] == "call"])
        puts = normalize_chain(opts[opts["option_type"] == "put"])
        return calls, puts

    @ttl_cache(120)
    def spot(self, ticker):
        j = self._get("/markets/quotes", symbols=ticker)
        q = as_list((j.get("quotes") or {}).get("quote"))
        if not q or not q[0].get("last"):
            raise DataError(f"No Tradier quote for {ticker}")
        return float(q[0]["last"])

    @ttl_cache(1800)
    def history(self, ticker, start, end):
        j = self._get("/markets/history", symbol=ticker, interval="daily",
                      start=str(pd.Timestamp(start).date()), end=str(pd.Timestamp(end).date()))
        days = pd.DataFrame(as_list((j.get("history") or {}).get("day")))
        if days.empty:
            raise DataError(f"No Tradier history for {ticker}")
        days.index = pd.to_datetime(days.pop("date"))
        days = days.rename(columns=str.title)
        return normalize_prices(days[["Open", "High", "Low", "Close", "Volume"]])

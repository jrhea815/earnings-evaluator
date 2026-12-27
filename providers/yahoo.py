"""Yahoo Finance through yfinance: options, prices, earnings history, fundamentals and news."""
from __future__ import annotations

import math

import pandas as pd
import yfinance as yf

from core.earnings import normalize_prices
from core.trading_calendar import ET
from providers.base import DataError, MarketData, normalize_chain
from providers.http import retry, throttle, ttl_cache

MIN_INTERVAL = 0.35      # seconds between Yahoo calls


def _call(fn, what: str):
    def go():
        throttle("yahoo", MIN_INTERVAL)
        return fn()
    try:
        return retry(go, attempts=3, base_delay=2.0)
    except Exception as exc:
        raise DataError(f"Yahoo {what} failed ({type(exc).__name__}: {str(exc)[:120]})") from exc


@ttl_cache(600)
def _ticker(sym: str) -> yf.Ticker:
    return yf.Ticker(sym)


class YahooData(MarketData):
    name = "Yahoo Finance"

    def expirations(self, ticker):
        return self._expirations(ticker)

    @staticmethod
    @ttl_cache(900)
    def _expirations(ticker):
        exps = _call(lambda: list(_ticker(ticker).options or []), f"expirations for {ticker}")
        if not exps:
            raise DataError(f"No listed options for {ticker} on Yahoo")
        return exps

    def chain(self, ticker, expiry):
        return self._chain(ticker, expiry)

    @staticmethod
    @ttl_cache(300)
    def _chain(ticker, expiry):
        ch = _call(lambda: _ticker(ticker).option_chain(expiry), f"chain {ticker} {expiry}")
        calls, puts = normalize_chain(ch.calls), normalize_chain(ch.puts)
        if calls.empty or puts.empty:
            raise DataError(f"Empty option chain for {ticker} {expiry}")
        under = getattr(ch, "underlying", None) or {}
        price = under.get("regularMarketPrice")
        if price:
            YahooData._spot_seen[ticker] = float(price)
        return calls, puts

    _spot_seen: dict = {}

    def spot(self, ticker):
        return self._spot(ticker)

    @staticmethod
    @ttl_cache(300)
    def _spot(ticker):
        info = YahooData._info(ticker)
        for k in ("currentPrice", "regularMarketPrice"):
            v = info.get(k)
            if v and not (isinstance(v, float) and math.isnan(v)):
                return float(v)
        if ticker in YahooData._spot_seen:
            return YahooData._spot_seen[ticker]
        h = _call(lambda: _ticker(ticker).history(period="5d", auto_adjust=True), f"price for {ticker}")
        if h is None or h.empty:
            raise DataError(f"No price for {ticker} on Yahoo")
        return float(h["Close"].iloc[-1])

    @staticmethod
    @ttl_cache(1800)
    def _info(ticker) -> dict:
        try:
            return _call(lambda: _ticker(ticker).info or {}, f"quote summary for {ticker}")
        except DataError:
            return {}

    def history(self, ticker, start, end):
        return self._history(ticker, str(pd.Timestamp(start).date()), str(pd.Timestamp(end).date()))

    @staticmethod
    @ttl_cache(1800)
    def _history(ticker, start, end):
        h = _call(lambda: _ticker(ticker).history(start=start, end=end, auto_adjust=True), f"price history for {ticker}")
        if h is None or h.empty:
            raise DataError(f"No price history for {ticker} on Yahoo")
        return normalize_prices(h[["Open", "High", "Low", "Close", "Volume"]])

    def earnings_dates(self, ticker, limit=40):
        return self._earnings_dates(ticker, limit)

    @staticmethod
    @ttl_cache(3600)
    def _earnings_dates(ticker, limit):
        ed = _call(lambda: _ticker(ticker).get_earnings_dates(limit=limit), f"earnings dates for {ticker}")
        if ed is None or ed.empty:
            raise DataError(f"No earnings history for {ticker} on Yahoo")
        idx = pd.DatetimeIndex(ed.index)
        if idx.tz is not None:
            idx = idx.tz_convert(ET).tz_localize(None)
        out = ed.copy()
        out.index = idx
        return out

    def next_earnings(self, ticker):
        cal = _call(lambda: _ticker(ticker).calendar, f"calendar for {ticker}") or {}
        d = cal.get("Earnings Date") if isinstance(cal, dict) else None
        if isinstance(d, list):
            d = d[0] if d else None
        return {"date": pd.Timestamp(d) if d else None, "estimate": bool(cal.get("Is Earnings Date Estimate", False))}

    def fundamentals(self, ticker):
        t = _ticker(ticker)
        info = self._info(ticker)
        out = {k: info.get(k) for k in ("shortName", "sector", "industry", "trailingPE", "forwardPE", "marketCap",
                                        "dividendYield", "currentPrice")}
        out["errors"] = []
        for name in ("earnings_estimate", "revenue_estimate", "earnings_history"):
            try:
                df = _call(lambda: getattr(t, name), f"{name} for {ticker}")
                out[name] = df if df is not None and len(df) else None
            except DataError as e:
                out[name] = None
                out["errors"].append(str(e))
        return out

    def dividend_yield(self, ticker) -> float:
        """As a fraction. yfinance 1.9 reports dividendYield in percent (NKE: 4.93)."""
        v = self._info(ticker).get("dividendYield")
        try:
            v = float(v)
        except (TypeError, ValueError):
            return 0.0
        return 0.0 if math.isnan(v) or v <= 0 else v / 100

    def news(self, ticker):
        items = _call(lambda: _ticker(ticker).news or [], f"news for {ticker}")
        out = []
        for n in items:
            c = n.get("content", n)
            title = c.get("title", "")
            when = c.get("pubDate") or c.get("providerPublishTime") or ""
            if isinstance(when, (int, float)):
                when = pd.to_datetime(when, unit="s").strftime("%Y-%m-%d %H:%M")
            pub = (c.get("provider") or {}).get("displayName") or c.get("publisher", "")
            if title:
                out.append({"source": "news", "when": str(when)[:16].replace("T", " "), "text": title, "tag": pub})
        return out


def yahoo_calendar_day(day, min_market_cap: float = 0) -> list[dict]:
    """Yahoo's earnings calendar for one day (fallback when Nasdaq fails), paginated past the 100-row cap."""
    from core.trading_calendar import AFTER_CLOSE, BEFORE_OPEN, UNKNOWN
    d = pd.Timestamp(day).normalize()
    rows, offset = [], 0
    while True:
        cal = yf.Calendars(start=d.date(), end=(d + pd.Timedelta(days=1)).date())
        df = _call(lambda: cal.get_earnings_calendar(market_cap=min_market_cap or None, filter_most_active=False,
                                                     limit=100, offset=offset, force=True),
                   f"earnings calendar for {d:%Y-%m-%d}")
        if df is None or df.empty:
            break
        for sym, r in df.iterrows():
            ts = pd.Timestamp(r.get("Event Start Date"))
            ts_et = ts.tz_convert(ET) if ts.tzinfo else ts
            if ts_et.normalize().tz_localize(None) != d:
                continue
            timing = str(r.get("Timing", "")).upper()
            rows.append({"ticker": str(sym).upper().replace(".", "-"), "company": r.get("Company", ""),
                         "report_date": d.date(),
                         "when": {"BMO": BEFORE_OPEN, "AMC": AFTER_CLOSE}.get(timing, UNKNOWN),
                         "market_cap": float(r.get("Marketcap") or float("nan")),
                         "fiscal_quarter": str(r.get("Event Name", "")).replace(" Earnings Announcement", ""),
                         "eps_forecast": r.get("EPS Estimate")})
        if len(df) < 100:
            break
        offset += 100
    return rows

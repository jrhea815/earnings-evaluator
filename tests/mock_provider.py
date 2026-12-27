"""A deterministic fake provider for offline tests. Test-only data: never used by the app."""
from __future__ import annotations

import numpy as np
import pandas as pd

from core import trading_calendar as tc
from core.pricing import bs_price
from providers.base import DataError, MarketData, normalize_chain

AS_OF = pd.Timestamp("2026-11-10")
REPORT = pd.Timestamp("2026-11-12")        # after close -> reacts Fri 11-13


class MockData(MarketData):
    name = "mock"

    def __init__(self, spot=100.0, event_vol=0.95, base_vol=0.45, jump_sd=9.0, seed=4, stale=False,
                 fail=()):
        self.s0, self.ev, self.bv, self.stale, self.fail = spot, event_vol, base_vol, stale, set(fail)
        rng = np.random.default_rng(seed)
        days = tc.nyse().sessions_in_range("2017-06-01", "2026-12-31")
        self.reports = [pd.Timestamp(f"{y}-{m:02d}-12 16:05") for y in range(2017, 2027) for m in (2, 5, 8, 11)]
        self.reports = [r for r in self.reports if r.normalize() <= REPORT]
        rets = rng.normal(0, 0.02, len(days))
        for r in self.reports:
            if r.normalize() < REPORT:
                react = tc.reaction_session(r.normalize(), tc.AFTER_CLOSE)
                if react in days:
                    rets[days.get_loc(react)] += rng.normal(0, jump_sd / 100)
        close = np.exp(np.cumsum(rets))
        close = close / close[days.get_loc(tc.session_on_or_before(AS_OF))] * spot
        self.px = pd.DataFrame({"Open": close, "High": close, "Low": close, "Close": close,
                                "Volume": rng.integers(8e5, 1.2e6, len(days)).astype(float)}, index=days)

    def _check(self, what, ticker):
        if what in self.fail or ticker in self.fail:
            raise DataError(f"mock {what} failed for {ticker}")

    def expirations(self, ticker):
        self._check("expirations", ticker)
        return ["2026-11-13", "2026-11-20", "2026-12-18"]

    def chain(self, ticker, expiry):
        self._check("chain", ticker)
        T = tc.year_fraction(AS_OF, expiry)
        # total variance = base * T + event variance, so the term structure isolates the event
        event_var = (self.ev ** 2 - self.bv ** 2) * tc.year_fraction(AS_OF, "2026-11-13")
        vol = np.sqrt((self.bv ** 2 * T + event_var) / T)
        strikes = np.arange(60, 140.1, 2.5)
        out = []
        for kind in ("C", "P"):
            rows = []
            for k in strikes:
                mid = float(bs_price(self.s0, k, T, 0.04, vol, kind))
                h = max(mid * 0.03, 0.02)
                bid, ask = (0.0, 0.0) if self.stale else (round(max(mid - h, 0.01), 2), round(mid + h, 2))
                rows.append({"strike": k, "bid": bid, "ask": ask, "lastPrice": round(mid, 2), "volume": 120,
                             "openInterest": 400})
            out.append(normalize_chain(pd.DataFrame(rows)))
        return out[0], out[1]

    def spot(self, ticker):
        return self.s0

    def history(self, ticker, start, end):
        self._check("history", ticker)
        return self.px[(self.px.index >= pd.Timestamp(start)) & (self.px.index < pd.Timestamp(end))]

    def earnings_dates(self, ticker, limit=40):
        self._check("earnings", ticker)
        idx = pd.DatetimeIndex(self.reports[-limit:])
        return pd.DataFrame({"EPS Estimate": 1.0, "Reported EPS": 1.1, "Surprise(%)": 10.0}, index=idx)

    def next_earnings(self, ticker):
        return {"date": REPORT, "estimate": False}

    def dividend_yield(self, ticker):
        return 0.0

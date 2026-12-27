"""Pick the provider: Yahoo by default; Tradier for options and prices when a TRADIER_TOKEN is set.
Yahoo still supplies earnings history, fundamentals and news, which Tradier does not have."""
from __future__ import annotations

import os

from providers.base import DataError, MarketData
from providers.yahoo import YahooData


class Composite(MarketData):
    """Options and prices from `primary`, falling back to Yahoo; everything else from Yahoo."""

    def __init__(self, primary: MarketData, yahoo: YahooData):
        self.primary, self.yahoo = primary, yahoo
        self.name = f"{primary.name} + Yahoo"
        self.problems: list[str] = []

    def _try(self, method, *args):
        try:
            return getattr(self.primary, method)(*args)
        except DataError as e:
            self.problems.append(str(e))
            return getattr(self.yahoo, method)(*args)

    def expirations(self, t): return self._try("expirations", t)
    def chain(self, t, e): return self._try("chain", t, e)
    def spot(self, t): return self._try("spot", t)
    def history(self, t, s, e): return self._try("history", t, s, e)
    def earnings_dates(self, t, limit=40): return self.yahoo.earnings_dates(t, limit)
    def next_earnings(self, t): return self.yahoo.next_earnings(t)
    def fundamentals(self, t): return self.yahoo.fundamentals(t)
    def news(self, t): return self.yahoo.news(t)
    def dividend_yield(self, t): return self.yahoo.dividend_yield(t)


def get_provider(secrets: dict | None = None) -> MarketData:
    """secrets: a dict like st.secrets; environment variables are checked too."""
    secrets = secrets or {}
    token = secrets.get("TRADIER_TOKEN") or os.environ.get("TRADIER_TOKEN")
    yahoo = YahooData()
    if token:
        from providers.tradier import TradierData
        sandbox = str(secrets.get("TRADIER_SANDBOX", os.environ.get("TRADIER_SANDBOX", "true"))).lower() != "false"
        return Composite(TradierData(token, sandbox=sandbox), yahoo)
    return yahoo

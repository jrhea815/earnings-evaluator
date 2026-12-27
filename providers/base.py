"""The provider interface. Chains come back with the same columns from every provider:
strike, bid, ask, lastPrice, volume, openInterest. IV and Greeks are always computed by core.pricing."""
from __future__ import annotations

from abc import ABC, abstractmethod

import pandas as pd

CHAIN_COLS = ["strike", "bid", "ask", "lastPrice", "volume", "openInterest"]


class DataError(Exception):
    """A source failed or returned nothing usable. The message is shown to the user as-is."""


class MarketData(ABC):
    name = "base"

    # ---- options (every provider) ----
    @abstractmethod
    def expirations(self, ticker: str) -> list[str]: ...

    @abstractmethod
    def chain(self, ticker: str, expiry: str) -> tuple[pd.DataFrame, pd.DataFrame]:
        """(calls, puts) with CHAIN_COLS."""

    @abstractmethod
    def spot(self, ticker: str) -> float: ...

    @abstractmethod
    def history(self, ticker: str, start, end) -> pd.DataFrame:
        """Daily Open, High, Low, Close, Volume with a naive date index."""

    # ---- earnings and fundamentals (Yahoo only; others raise DataError) ----
    def earnings_dates(self, ticker: str, limit: int = 40) -> list[pd.Timestamp]:
        raise DataError(f"{self.name} has no earnings history")

    def next_earnings(self, ticker: str) -> dict:
        raise DataError(f"{self.name} has no earnings calendar")

    def fundamentals(self, ticker: str) -> dict:
        raise DataError(f"{self.name} has no fundamentals")

    def news(self, ticker: str) -> list[dict]:
        raise DataError(f"{self.name} has no news")


def normalize_chain(df: pd.DataFrame | None) -> pd.DataFrame:
    if df is None or len(df) == 0:
        return pd.DataFrame(columns=CHAIN_COLS)
    out = df.copy()
    for c in CHAIN_COLS:
        if c not in out:
            out[c] = 0.0
        out[c] = pd.to_numeric(out[c], errors="coerce")
    out["volume"] = out["volume"].fillna(0)
    out["openInterest"] = out["openInterest"].fillna(0)
    return out[CHAIN_COLS].sort_values("strike").reset_index(drop=True)

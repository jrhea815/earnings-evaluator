"""Made-up price series and positions for offline tests. Test-only data: never used by the app."""
from __future__ import annotations

import numpy as np
import pandas as pd

from core import trading_calendar as tc


def bars(close, spread: float = 0.003, end: str = "2027-01-12", lows=None) -> pd.DataFrame:
    """Daily bars on NYSE sessions ending at `end`; High/Low a small band around the close."""
    close = np.asarray(close, dtype=float)
    days = tc.nyse().sessions_in_range("2020-01-02", end)[-len(close):]
    hi = close * (1 + spread)
    lo = close * (1 - spread) if lows is None else np.asarray(lows, dtype=float)
    return pd.DataFrame({"Open": close, "High": hi, "Low": lo, "Close": close, "Volume": 1e6}, index=days)


def uptrend(n=300, a=50.0, b=100.0):
    return bars(np.linspace(a, b, n))


def downtrend(n=300, a=100.0, b=50.0):
    return bars(np.linspace(a, b, n))


def range_bound(n=300, mid=100.0, amp=5.0, period=40):
    """Oscillates between mid-amp and mid+amp: repeated swing highs and lows (hard levels)."""
    t = np.arange(n)
    return bars(mid + amp * np.sin(2 * np.pi * t / period))

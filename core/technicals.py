"""Chart levels from daily closes: SMAs, RSI(14), swing support/resistance, 52-week range.

Context for strike placement only. Price-trend features did not predict earnings direction in our walk-forward
test, so nothing here changes a ranking.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd


def rsi(close: pd.Series, n: int = 14) -> float:
    """Wilder's RSI on the last n periods."""
    d = close.diff().dropna()
    if len(d) < n + 1:
        return float("nan")
    up, down = d.clip(lower=0), -d.clip(upper=0)
    au = up.ewm(alpha=1 / n, adjust=False).mean().iloc[-1]
    ad = down.ewm(alpha=1 / n, adjust=False).mean().iloc[-1]
    if ad == 0:
        return 100.0
    return float(100 - 100 / (1 + au / ad))


def swing_levels(prices: pd.DataFrame, window: int = 5, lookback: int = 180) -> tuple[list[float], list[float]]:
    """Swing lows and highs: a bar whose low (high) is the lowest (highest) within ±window bars.

    Uses High/Low when present, else Close. Nearby levels (within 1%) are merged.
    """
    p = prices.iloc[-lookback:]
    lo = p["Low"] if "Low" in p else p["Close"]
    hi = p["High"] if "High" in p else p["Close"]
    lows, highs = [], []
    for i in range(window, len(p) - window):
        seg_l, seg_h = lo.iloc[i - window:i + window + 1], hi.iloc[i - window:i + window + 1]
        if lo.iloc[i] == seg_l.min():
            lows.append(float(lo.iloc[i]))
        if hi.iloc[i] == seg_h.max():
            highs.append(float(hi.iloc[i]))
    return _merge(lows), _merge(highs)


def _merge(levels: list[float], tol: float = 0.01) -> list[float]:
    out: list[list[float]] = []
    for v in sorted(levels):
        if out and abs(v / np.mean(out[-1]) - 1) <= tol:
            out[-1].append(v)
        else:
            out.append([v])
    return [float(np.mean(g)) for g in out]


def technicals(prices: pd.DataFrame, as_of=None) -> dict:
    p = prices if as_of is None else prices[prices.index <= pd.Timestamp(as_of)]
    c = p["Close"].dropna()
    if len(c) < 20:
        return {"status": "not enough price history"}
    spot = float(c.iloc[-1])
    sma = {n: float(c.iloc[-n:].mean()) if len(c) >= n else None for n in (20, 50, 200)}
    lows, highs = swing_levels(p)
    support = sorted([v for v in lows if v < spot], reverse=True)[:3]
    resistance = sorted([v for v in highs if v > spot])[:3]
    yr = c.iloc[-252:]
    r = rsi(c)
    return {
        "status": "ok", "close": spot, "sma20": sma[20], "sma50": sma[50], "sma200": sma[200], "rsi14": r,
        "rsi_label": "overbought (70+)" if r >= 70 else "oversold (30 or less)" if r <= 30 else "neutral",
        "support": support, "resistance": resistance,
        "high_52w": float(yr.max()), "low_52w": float(yr.min()),
        "trend": _trend(spot, sma),
    }


def _trend(spot, sma) -> str:
    s50, s200 = sma.get(50), sma.get(200)
    if s50 is None or s200 is None:
        return "not enough history"
    if spot > s50 > s200:
        return "above the 50- and 200-day averages (uptrend)"
    if spot < s50 < s200:
        return "below the 50- and 200-day averages (downtrend)"
    return "mixed (between its 50- and 200-day averages)"


def strike_context(legs: list[dict], tech: dict, spot: float) -> list[str]:
    """Plain lines on where each short strike sits against support/resistance and the averages."""
    if tech.get("status") != "ok":
        return []
    out = []
    marks = [("20-day average", tech.get("sma20")), ("50-day average", tech.get("sma50")),
             ("200-day average", tech.get("sma200"))]
    marks += [("support", v) for v in tech.get("support") or []] + [("resistance", v) for v in tech.get("resistance") or []]
    for l in legs:
        if l["qty"] >= 0:
            continue
        k = float(l["strike"])
        side = "put" if l["kind"] == "P" else "call"
        near = [(n, v) for n, v in marks if v and abs(v / k - 1) <= 0.015]
        between = [(n, v) for n, v in marks if v and min(spot, k) < v < max(spot, k)]
        line = f"Short {k:g} {side} ({(k / spot - 1) * 100:+.1f}% from spot)"
        if between:
            names = ", ".join(f"{n} {v:,.2f}" for n, v in sorted(between, key=lambda x: abs(x[1] - spot)))
            line += f": price must get through {names} first"
        elif near:
            line += ": sits right at " + ", ".join(f"{n} {v:,.2f}" for n, v in near)
        else:
            line += ": no chart level between it and the current price"
        out.append(line + ".")
    return out

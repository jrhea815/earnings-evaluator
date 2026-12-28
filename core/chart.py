"""Rule 2: does the daily chart support this specific trade? Pass or fail only; never changes EV or probabilities.

Split-adjusted daily bars (Open/High/Low/Close). Definitions follow the spec:
- Trend: up if close > 50 SMA > 200 SMA and the 50 SMA is above its value 20 sessions ago; down is the mirror.
- Levels: 50/100/200 SMAs and 12-month swing highs/lows (5 bars either side), grouped within 0.5 ATR(14).
- Hard: the 200 SMA; a 50/100 SMA tested 2+ times in 6 months; a swing group with 3+ touches; or two different
  kinds of level within 0.5 ATR of each other.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from core.structures import CALL_SPREAD, CONDOR, PUT_SPREAD, STRADDLE, STRANGLE

UP, DOWN, SIDEWAYS = "up", "down", "sideways"
SMA_NS = (20, 50, 100, 200)
LEVEL_SMAS = (50, 100, 200)


def atr(p: pd.DataFrame, n: int = 14) -> float:
    """Wilder's average true range."""
    h, l, c = p["High"], p["Low"], p["Close"]
    tr = pd.concat([h - l, (h - c.shift()).abs(), (l - c.shift()).abs()], axis=1).max(axis=1).dropna()
    if len(tr) < n:
        return float("nan")
    return float(tr.ewm(alpha=1 / n, adjust=False).mean().iloc[-1])


def trend(close: pd.Series, slope_days: int = 20) -> str:
    if len(close) < 200 + slope_days:
        return SIDEWAYS
    s50, s200 = close.rolling(50).mean(), close.rolling(200).mean()
    c, a, b, a_then = close.iloc[-1], s50.iloc[-1], s200.iloc[-1], s50.iloc[-1 - slope_days]
    if c > a > b and a > a_then:
        return UP
    if c < a < b and a < a_then:
        return DOWN
    return SIDEWAYS


def swing_points(p: pd.DataFrame, window: int = 5, lookback: int = 252) -> list[dict]:
    """Bars whose high (low) is the highest (lowest) within ±window bars, over the last `lookback` bars."""
    q = p.iloc[-lookback:]
    hi, lo = q["High"].to_numpy(float), q["Low"].to_numpy(float)
    out = []
    for i in range(window, len(q) - window):
        if hi[i] == hi[i - window:i + window + 1].max():
            out.append({"price": float(hi[i]), "kind": "high", "date": q.index[i]})
        if lo[i] == lo[i - window:i + window + 1].min():
            out.append({"price": float(lo[i]), "kind": "low", "date": q.index[i]})
    return out


def group_swings(points: list[dict], atr_val: float, tol: float = 0.5) -> list[dict]:
    """Group swing points whose prices sit within tol x ATR of the group's average."""
    groups: list[list[float]] = []
    for v in sorted(pt["price"] for pt in points):
        if groups and abs(v - np.mean(groups[-1])) <= tol * atr_val:
            groups[-1].append(v)
        else:
            groups.append([v])
    return [{"price": float(np.mean(g)), "touches": len(g)} for g in groups]


def sma_tests(p: pd.DataFrame, n: int, atr_val: float, near: float = 0.25, lookback: int = 126) -> int:
    """Times price came within `near` ATR of the n-day SMA, then closed back on the same side (6 months).
    Consecutive testing bars count once."""
    s = p["Close"].rolling(n).mean()
    q = p.assign(sma=s).iloc[-lookback:].dropna(subset=["sma"])
    count, prev = 0, False
    for _, b in q.iterrows():
        above = b["Low"] <= b["sma"] + near * atr_val and b["Close"] > b["sma"]
        below = b["High"] >= b["sma"] - near * atr_val and b["Close"] < b["sma"]
        hit = bool(above or below)
        if hit and not prev:
            count += 1
        prev = hit
    return count


def analyze(prices: pd.DataFrame, cfg, as_of=None) -> dict:
    """Trend, SMAs, ATR and every level with its hard/soft verdict and why."""
    p = prices if as_of is None else prices[prices.index <= pd.Timestamp(as_of)]
    p = p.dropna(subset=["Close"])
    if len(p) < 60 or not {"High", "Low"} <= set(p.columns):
        return {"status": "not enough price history"}
    c = p["Close"]
    a = atr(p)
    sma = {n: float(c.rolling(n).mean().iloc[-1]) if len(c) >= n else None for n in SMA_NS}
    s50 = c.rolling(50).mean()
    s50_then = float(s50.iloc[-1 - cfg.trend_slope_days]) if len(c) >= 50 + cfg.trend_slope_days else None
    levels = []
    for n in LEVEL_SMAS:
        if sma[n] is None:
            continue
        tests = sma_tests(p, n, a, cfg.test_atr, cfg.test_lookback) if n != 200 else None
        hard, why = (True, "200-day SMA") if n == 200 else \
            (tests >= cfg.min_sma_tests, f"tested {tests}x in 6 months")
        levels.append({"price": sma[n], "kind": f"sma{n}", "label": f"{n}-day SMA", "hard": hard,
                       "why": why if hard else f"only tested {tests}x in 6 months", "touches": tests})
    for g in group_swings(swing_points(p, cfg.swing_window, cfg.swing_lookback), a, cfg.group_atr):
        hard = g["touches"] >= cfg.min_swing_touches
        levels.append({"price": g["price"], "kind": "swing", "label": "swing level", "hard": hard,
                       "why": f"{g['touches']} touches", "touches": g["touches"]})
    mark_confluence(levels, a, cfg.group_atr)
    levels.sort(key=lambda x: x["price"])
    return {"status": "ok", "close": float(c.iloc[-1]), "atr": a, "trend": trend(c, cfg.trend_slope_days),
            "sma": sma, "sma50_then": s50_then, "levels": levels}


def mark_confluence(levels: list[dict], atr_val: float, tol: float = 0.5) -> None:
    """Two different kinds of level within tol x ATR of each other make both hard."""
    for lv in levels:
        if lv["hard"]:
            continue
        near = [o for o in levels if o is not lv and o["kind"] != lv["kind"]
                and abs(o["price"] - lv["price"]) <= tol * atr_val]
        if near:
            lv["hard"], lv["why"] = True, f"next to the {near[0]['label']}"


# ---------------------------------------------------------------- level lookups
def hard_levels(ch: dict) -> list[dict]:
    return [l for l in ch.get("levels", []) if l["hard"]]


def hard_between(ch: dict, a: float, b: float) -> list[dict]:
    lo, hi = min(a, b), max(a, b)
    return [l for l in hard_levels(ch) if lo < l["price"] < hi]


def next_hard(ch: dict, price: float, direction: int) -> dict | None:
    """Nearest hard level above (direction +1) or below (-1) the price."""
    pool = [l for l in hard_levels(ch) if (l["price"] - price) * direction > 0]
    return min(pool, key=lambda l: abs(l["price"] - price)) if pool else None


def next_level(ch: dict, price: float, direction: int) -> dict | None:
    """Nearest level of any kind above or below the price."""
    pool = [l for l in ch.get("levels", []) if (l["price"] - price) * direction > 0]
    return min(pool, key=lambda l: abs(l["price"] - price)) if pool else None


def money(x: float) -> str:
    return f"${x:,.2f}"


def describe(ch: dict) -> str:
    """'Uptrend. Above rising 50-day SMA.' style opening."""
    t = {UP: "Uptrend.", DOWN: "Downtrend.", SIDEWAYS: "Sideways."}[ch["trend"]]
    s50, then, c = ch["sma"].get(50), ch.get("sma50_then"), ch["close"]
    if s50 is None:
        return t
    slope = "rising " if then and s50 > then else "falling " if then and s50 < then else ""
    return f"{t} {'Above' if c > s50 else 'Below'} {slope}50-day SMA ({money(s50)})."


def _lv(l: dict) -> str:
    return f"{l['label']} {money(l['price'])}"


# ---------------------------------------------------------------- the rule per structure
def check(name: str, spot: float, breakevens: list[float], legs: list, ch: dict, cfg) -> dict:
    """{'ok': bool, 'text': chart line for the card, 'reason': why it failed (or '')}.

    breakevens: at the reaction close after the IV crush. legs: objects with qty, kind, strike.
    """
    if ch.get("status") != "ok":
        return {"ok": False, "text": "", "reason": ch.get("status", "no chart")}
    a, head = ch["atr"], describe(ch)
    above = [b for b in breakevens if b > spot]
    below = [b for b in breakevens if b < spot]

    if name in (CALL_SPREAD, PUT_SPREAD):
        d = 1 if name == CALL_SPREAD else -1
        want = UP if d == 1 else DOWN
        floor = next_hard(ch, spot, -d)                     # support for a call spread, resistance for a put
        near = floor is not None and 0 <= (spot - floor["price"]) * d <= cfg.near_level_atr * a
        side = "support" if d == 1 else "resistance"
        if not (ch["trend"] == want or (ch["trend"] == SIDEWAYS and near)):
            art = "an uptrend" if d == 1 else "a downtrend"
            return {"ok": False, "text": head, "reason": f"needs {art}, or sideways within 0.5 ATR of hard {side}; "
                                                         f"chart is {ch['trend']}"}
        be = (min(above) if above else None) if d == 1 else (max(below) if below else None)
        if be is None:
            return {"ok": False, "text": head, "reason": "no breakeven at the reaction close"}
        wall = next_hard(ch, spot, d)
        wall_name = "resistance" if d == 1 else "support"
        if wall is not None and (wall["price"] - be) * d <= 0:
            return {"ok": False, "text": head, "reason": f"breakeven {money(be)} is past hard {wall_name} at "
                                                         f"{money(wall['price'])}"}
        extra = f" Next hard {wall_name} {money(wall['price'])}." if wall else f" No hard {wall_name} before breakeven."
        if ch["trend"] == SIDEWAYS:
            extra = f" Sitting on hard {side} ({_lv(floor)})." + extra
        return {"ok": True, "text": head + extra, "reason": ""}

    if name == CONDOR:
        sp = max(l.strike for l in legs if l.kind == "P" and l.qty < 0)
        sc = min(l.strike for l in legs if l.kind == "C" and l.qty < 0)
        sup = [l for l in hard_between(ch, sp, spot)]
        res = [l for l in hard_between(ch, spot, sc)]
        if not sup:
            return {"ok": False, "text": head, "reason": f"no hard support between the price and the {sp:g} put"}
        if not res:
            return {"ok": False, "text": head, "reason": f"no hard resistance between the price and the {sc:g} call"}
        s, r = max(sup, key=lambda l: l["price"]), min(res, key=lambda l: l["price"])
        return {"ok": True, "text": f"{head} Hard support {_lv(s)} above the {sp:g} put; hard resistance {_lv(r)} "
                                    f"below the {sc:g} call.", "reason": "", "support": s, "resistance": r}

    if name in (STRADDLE, STRANGLE):
        if not above or not below:
            return {"ok": False, "text": head, "reason": "no breakeven on both sides at the reaction close"}
        up_clear = not hard_between(ch, spot, min(above))
        dn_clear = not hard_between(ch, max(below), spot)
        if not (up_clear or dn_clear):
            return {"ok": False, "text": head, "reason": "hard levels block both breakevens"}
        sides = " and ".join(s for s, ok in (("up", up_clear), ("down", dn_clear)) if ok)
        return {"ok": True, "text": f"{head} Clear path to breakeven {sides}.", "reason": ""}

    return {"ok": False, "text": head, "reason": f"no chart rule for {name}"}


def series(prices: pd.DataFrame, as_of=None, n: int = 126) -> dict:
    """The last n daily bars (about 6 months) with the 20/50/100/200 SMAs, for the card's chart. JSON-friendly."""
    p = prices if as_of is None else prices[prices.index <= pd.Timestamp(as_of)]
    p = p.dropna(subset=["Close"])
    c = p["Close"]
    smas = {n_: c.rolling(n_).mean() for n_ in SMA_NS}
    q = p.iloc[-n:]
    rnd = lambda s: [None if pd.isna(v) else round(float(v), 4) for v in s]
    return {"date": [str(d.date()) for d in q.index], "open": rnd(q["Open"]), "high": rnd(q["High"]),
            "low": rnd(q["Low"]), "close": rnd(q["Close"]),
            **{f"sma{n_}": rnd(smas[n_].loc[q.index]) for n_ in SMA_NS}}

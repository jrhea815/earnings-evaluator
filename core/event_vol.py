"""Isolate the earnings move priced into options from ordinary day-to-day volatility."""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from core.pricing import bs_price, implied_vol, quote

SQRT_2_OVER_PI = math.sqrt(2 / math.pi)
M_TERM, M_RV, M_STRADDLE = "term structure", "realized vol", "straddle / price"
MAX_STRIKE_GAP_PCT = 5.0   # nearest strike further than this from the stock gets flagged


def expiries_covering(expiries, reaction_date) -> list[str]:
    """Listed expiries on or after the reaction session, nearest first."""
    react = pd.Timestamp(reaction_date).normalize()
    return [e for e in sorted(expiries) if pd.Timestamp(e).normalize() >= react]


def atm_strike(calls: pd.DataFrame, puts: pd.DataFrame, spot: float) -> float | None:
    common = sorted(set(calls["strike"]) & set(puts["strike"]))
    return min(common, key=lambda k: abs(k - spot)) if common else None


def atm_snapshot(calls: pd.DataFrame, puts: pd.DataFrame, spot: float, T: float, r: float, q: float = 0.0) -> dict | None:
    """ATM strike, mids, spread, OI and Black-Scholes IV (from mids) for one expiry."""
    k = atm_strike(calls, puts, spot)
    if k is None or T <= 0:
        return None
    c = calls.loc[calls["strike"] == k].iloc[0]
    p = puts.loc[puts["strike"] == k].iloc[0]
    cq, pq = quote(c.get("bid"), c.get("ask"), c.get("lastPrice")), quote(p.get("bid"), p.get("ask"), p.get("lastPrice"))
    c_iv = implied_vol(cq["mid"], spot, k, T, r, "C", q)
    p_iv = implied_vol(pq["mid"], spot, k, T, r, "P", q)
    # IV only from legs with a two-sided quote; a stale last trade (IBN put, Dec 2026: 337%) is never averaged in.
    fresh = [v for v, qt in ((c_iv, cq), (p_iv, pq)) if not qt["stale"] and not math.isnan(v)]
    any_iv = [v for v in (c_iv, p_iv) if not math.isnan(v)]
    ivs, iv_source = (fresh, "two-sided quotes") if fresh else (any_iv, "stale last trades")
    spreads = [s for s in (cq["spread_pct"], pq["spread_pct"]) if not math.isnan(s)]
    oi = sum(int(np.nan_to_num(float(x.get("openInterest") or 0))) for x in (c, p))
    iv = float(np.mean(ivs)) if ivs else float("nan")
    # Straddle priced at the stock price from the ATM IV. Equal to call + put mid when the strike sits at the
    # money, and not inflated by intrinsic value when the nearest listed strike is far away.
    atm_straddle = (float(bs_price(spot, spot, T, r, iv, "C", q) + bs_price(spot, spot, T, r, iv, "P", q))
                    if not math.isnan(iv) else float("nan"))
    return {"strike": float(k), "T": T, "call_mid": cq["mid"], "put_mid": pq["mid"],
            "straddle": atm_straddle, "straddle_at_strike": cq["mid"] + pq["mid"],
            "strike_gap_pct": abs(k / spot - 1) * 100, "call_iv": c_iv, "put_iv": p_iv,
            "iv": iv, "iv_source": iv_source if ivs else "none",
            "spread_pct": max(spreads) if len(spreads) == 2 else float("nan"),
            "oi": oi, "stale": cq["stale"] or pq["stale"]}


def isolate_event(sigma1: float, T1: float, sigma2: float | None = None, T2: float | None = None,
                  rv: float | None = None, straddle: float | None = None, spot: float | None = None) -> dict:
    """Event variance from the term structure, with the two fallbacks from the spec.

        base_var  = (σ2²·T2 − σ1²·T1) / (T2 − T1)
        event_var = (σ1² − base_var)·T1
        implied_abs_move = sqrt(event_var)·sqrt(2/π)

    Fallback 1: base_var = 60-day realized vol², used when there is no T2 or a variance is not positive.
    Fallback 2: straddle / price (keeps ordinary volatility in; labeled).
    Moves are fractions (0.116 = 11.6%).
    """
    out = {"method": None, "base_vol": float("nan"), "event_var": float("nan"), "event_sd": float("nan"),
           "implied_abs_move": float("nan"),
           "unisolated_move": sigma1 * math.sqrt(T1) * SQRT_2_OVER_PI if sigma1 and T1 > 0 else float("nan"),
           "straddle_move": straddle / spot if straddle and spot else float("nan")}

    def done(method, base_var, event_var):
        sd = math.sqrt(event_var)
        out.update(method=method, base_vol=math.sqrt(base_var) if base_var and base_var > 0 else float("nan"),
                   event_var=event_var, event_sd=sd, implied_abs_move=sd * SQRT_2_OVER_PI)
        return out

    ok = lambda x: x is not None and not (isinstance(x, float) and math.isnan(x))
    if ok(sigma1) and T1 > 0:
        if ok(sigma2) and ok(T2) and T2 > T1:
            base_var = (sigma2 ** 2 * T2 - sigma1 ** 2 * T1) / (T2 - T1)
            event_var = (sigma1 ** 2 - base_var) * T1
            if base_var > 0 and event_var > 0:
                return done(M_TERM, base_var, event_var)
        if ok(rv) and rv > 0:
            event_var = (sigma1 ** 2 - rv ** 2) * T1
            if event_var > 0:
                return done(M_RV, rv ** 2, event_var)
    if ok(straddle) and ok(spot) and straddle > 0 and spot > 0:
        sd = (straddle / spot) / SQRT_2_OVER_PI
        out.update(method=M_STRADDLE, event_var=sd * sd, event_sd=sd, implied_abs_move=straddle / spot)
    return out


def sigma_after_crush(sigma_leg: float, T1: float, event_var: float, floor_var: float = 0.04) -> float:
    """Leg vol once the event has passed: sqrt(max((σ²·T1 − event_var) / T1, 0.04))."""
    return math.sqrt(max((sigma_leg ** 2 * T1 - event_var) / T1, floor_var))

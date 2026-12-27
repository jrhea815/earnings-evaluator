"""Short-straddle screener after Gallardo Loya, "Which Earnings Straddles to Sell? A Machine Learning Approach"
(SSRN 6522038, 2026).

The paper sells naked ATM straddles at t-1 and closes at t+1 (t = announcement date) and ranks them with gradient-
boosted trees fit on OptionMetrics history. We have no historical option prices, so:
  * the eight features are computed live where our data allows (two need our own logs to accumulate);
  * ranking uses a transparent, editable heuristic, labeled "paper heuristic, not fitted"; weights and directions
    are assumptions (only the abstract was available: the term-structure kink is the dominant signal);
  * the suggested trade is the defined-risk version: an iron butterfly (short straddle + long wings);
  * every live scan logs the features and real straddle quotes at t-1 and t+1, building our own training set.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from core import trading_calendar as tc
from core.pricing import quote

FEATURES = {
    # key: (label, code in the paper summary, unit)
    "kink": ("Term structure kink", "A5", "ratio"),
    "iv_hv": ("IV / 20d HV", "A6", "ratio"),
    "vol_surge": ("Option volume / OI", "B2", "ratio"),
    "vix": ("VIX level", "E7", "pts"),
    "implied_move": ("Implied move (straddle / price)", "A7", "%"),
    "iv_chg5": ("30d ATM IV, 5-session change", "A8", "%"),
    "ivrv_gap": ("Implied minus realized move, prior 4 reports", "C2", "pts"),
    "rv20": ("Realized vol, 20 sessions", "E3", "%"),
}
# Assumed: kink dominant (~6x), then IV/HV, volume surge, VIX, then the rest equal. Editable in Settings.
DEFAULT_WEIGHTS = {"kink": 6.0, "iv_hv": 1.6, "vol_surge": 1.4, "vix": 1.2, "implied_move": 1.0, "iv_chg5": 1.0,
                   "ivrv_gap": 1.0, "rv20": 1.0}
# Assumed direction of "more overpriced, better to sell": +1 higher is better, -1 lower is better.
DEFAULT_SIGNS = {"kink": 1, "iv_hv": 1, "vol_surge": 1, "vix": 1, "implied_move": 1, "iv_chg5": 1, "ivrv_gap": 1,
                 "rv20": -1}
MIN_POOL_FOR_QUINTILES = 25


# ---------------------------------------------------------------- expiries
def paper_expiries(expiries, report_date, min_days: int = 7, max_days: int = 45) -> tuple[str | None, str | None]:
    """(front, next): front = nearest expiry 7-45 calendar days after the announcement; next = the one after it."""
    d = pd.Timestamp(report_date).normalize()
    exps = sorted(expiries)
    for i, e in enumerate(exps):
        gap = (pd.Timestamp(e).normalize() - d).days
        if min_days <= gap <= max_days:
            return e, (exps[i + 1] if i + 1 < len(exps) else None)
    return None, None


def iv30(points: list[tuple[float, float]]) -> float:
    """30-day ATM IV by linear interpolation of total variance between the expiries around 30 days.

    points: (T in years, IV). Extrapolates flat outside the range.
    """
    pts = sorted((T, v) for T, v in points if T and T > 0 and v and not math.isnan(v))
    if not pts:
        return float("nan")
    target = 30 / 365
    if target <= pts[0][0]:
        return pts[0][1]
    if target >= pts[-1][0]:
        return pts[-1][1]
    for (t1, v1), (t2, v2) in zip(pts[:-1], pts[1:]):
        if t1 <= target <= t2:
            w = (target - t1) / (t2 - t1)
            var = (1 - w) * v1 * v1 * t1 + w * v2 * v2 * t2
            return math.sqrt(var / target)
    return float("nan")


# ---------------------------------------------------------------- the eight features
def realized_vol_20(prices: pd.DataFrame, as_of=None) -> float:
    c = prices["Close"]
    if as_of is not None:
        c = c[c.index <= pd.Timestamp(as_of)]
    r = np.log(c / c.shift(1)).dropna().iloc[-20:]
    return float(r.std(ddof=1) * math.sqrt(252)) if len(r) >= 15 else float("nan")


def straddle_quote(calls: pd.DataFrame, puts: pd.DataFrame, strike: float) -> dict:
    """Bid, ask, mid and spread % of premium for the ATM straddle at `strike`. Stale if either leg lacks a quote."""
    c = calls.loc[calls["strike"] == strike]
    p = puts.loc[puts["strike"] == strike]
    if c.empty or p.empty:
        return {"bid": float("nan"), "ask": float("nan"), "mid": float("nan"), "spread_pct": float("nan"), "stale": True}
    cq = quote(c["bid"].iloc[0], c["ask"].iloc[0], c["lastPrice"].iloc[0])
    pq = quote(p["bid"].iloc[0], p["ask"].iloc[0], p["lastPrice"].iloc[0])
    bid, ask = cq["bid"] + pq["bid"], cq["ask"] + pq["ask"]
    stale = cq["stale"] or pq["stale"]
    mid = cq["mid"] + pq["mid"]
    return {"bid": bid, "ask": ask, "mid": mid, "stale": stale,
            "spread_pct": (ask - bid) / mid * 100 if not stale and mid > 0 else float("nan")}


def volume_surge(chains: list[tuple[pd.DataFrame, pd.DataFrame]]) -> float:
    """Total option volume / total open interest over the expiries we pulled (front and next)."""
    vol = sum(float(c["volume"].sum() + p["volume"].sum()) for c, p in chains)
    oi = sum(float(c["openInterest"].sum() + p["openInterest"].sum()) for c, p in chains)
    return vol / oi if oi > 0 else float("nan")


def iv_change_5(iv_hist: pd.DataFrame, ticker: str, as_of, iv_now: float) -> float:
    """% change in 30d ATM IV versus about 5 sessions earlier, from our own IV log. NaN until the log has it."""
    if iv_hist is None or iv_hist.empty or not iv_now or math.isnan(iv_now):
        return float("nan")
    h = iv_hist[iv_hist["ticker"] == ticker]
    if h.empty:
        return float("nan")
    target = pd.Timestamp(as_of)
    for _ in range(5):
        target = tc.previous_session(target)
    h = h.assign(date=pd.to_datetime(h["date"]))
    near = h[(h["date"] >= target - pd.Timedelta(days=2)) & (h["date"] <= target + pd.Timedelta(days=2))]
    if near.empty:
        return float("nan")
    then = float(near.iloc[(near["date"] - target).abs().argsort().iloc[0]]["iv30"])
    return (iv_now / then - 1) * 100 if then > 0 else float("nan")


def ivrv_gap(straddle_log: pd.DataFrame, ticker: str, before, n: int = 4) -> float:
    """Average (implied move at t-1 minus realized |move| t-1 -> t+1), in % points, over the prior n logged reports."""
    if straddle_log is None or straddle_log.empty:
        return float("nan")
    h = straddle_log[(straddle_log["ticker"] == ticker) & straddle_log["exit_spot"].notna()
                     & (pd.to_datetime(straddle_log["report_date"]) < pd.Timestamp(before))]
    if len(h) < n:
        return float("nan")
    h = h.sort_values("report_date").tail(n)
    implied = h["entry_mid"].astype(float) / h["entry_spot"].astype(float) * 100
    realized = (h["exit_spot"].astype(float) / h["entry_spot"].astype(float) - 1).abs() * 100
    return float((implied - realized).mean())


def features(front: dict, nxt: dict | None, straddle: dict, spot: float, rv20: float, vix: float,
             chains: list, iv_chg5: float, gap: float) -> dict:
    """The eight predictors at t-1. front/nxt: atm_snapshot dicts for the paper's front and next expiries."""
    iv_f = front["iv"] if front else float("nan")
    iv_n = nxt["iv"] if nxt else float("nan")
    return {
        "kink": iv_f / iv_n - 1 if iv_n and not math.isnan(iv_n) and iv_n > 0 else float("nan"),
        "iv_hv": iv_f / rv20 if rv20 and not math.isnan(rv20) and rv20 > 0 else float("nan"),
        "vol_surge": volume_surge(chains),
        "vix": vix,
        "implied_move": straddle["mid"] / spot * 100 if spot and not math.isnan(straddle["mid"]) else float("nan"),
        "iv_chg5": iv_chg5,
        "ivrv_gap": gap,
        "rv20": rv20 * 100 if rv20 and not math.isnan(rv20) else float("nan"),
    }


# ---------------------------------------------------------------- heuristic score and quintiles
def heuristic_scores(rows: pd.DataFrame, weights: dict | None = None, signs: dict | None = None,
                     pool: pd.DataFrame | None = None) -> pd.DataFrame:
    """Score 0-1 = weighted average of each feature's percentile within the pool, in its "sell" direction.

    Missing features are skipped and the remaining weights renormalized; `n_features` says how many counted.
    Percentiles come from `pool` (current rows plus logged history) so a short list still gets a stable scale.
    """
    weights, signs = weights or DEFAULT_WEIGHTS, signs or DEFAULT_SIGNS
    pool = rows if pool is None or pool.empty else pd.concat([pool, rows], ignore_index=True)
    out = rows.copy()
    num = np.zeros(len(rows))
    den = np.zeros(len(rows))
    count = np.zeros(len(rows), dtype=int)
    for f, w in weights.items():
        if f not in rows or w <= 0:
            continue
        ref = pd.to_numeric(pool[f], errors="coerce").dropna().to_numpy()
        vals = pd.to_numeric(rows[f], errors="coerce").to_numpy()
        if len(ref) < 2:
            continue
        pct = np.array([np.nan if np.isnan(v) else (ref < v).mean() + 0.5 * (ref == v).mean() for v in vals])
        if signs.get(f, 1) < 0:
            pct = 1 - pct
        ok = ~np.isnan(pct)
        num[ok] += w * pct[ok]
        den[ok] += w
        count[ok] += 1
    out["score"] = np.where(den > 0, num / np.where(den > 0, den, 1), np.nan)
    out["n_features"] = count
    return out


def quintiles(scores: pd.Series, pool_scores: pd.Series | None = None) -> tuple[pd.Series, int, bool]:
    """(Q1..Q5 labels, pool size, reliable). Q1 = top 20% scores (most overpriced, best to sell)."""
    ref = pd.concat([pool_scores, scores]) if pool_scores is not None else scores
    ref = ref.dropna()
    n = len(ref)
    if n == 0:
        return pd.Series(["-"] * len(scores), index=scores.index), 0, False
    edges = np.quantile(ref, [0.2, 0.4, 0.6, 0.8])

    def lab(s):
        if pd.isna(s):
            return "-"
        return f"Q{5 - int(np.searchsorted(edges, s, side='right'))}"
    return scores.map(lab), n, n >= MIN_POOL_FOR_QUINTILES


# ---------------------------------------------------------------- costs and sizing
def cost_impact(straddle: dict) -> dict:
    """$ per straddle (x100) lost to the spread: half-spread (assumed fill) and full spread (natural)."""
    if straddle["stale"] or math.isnan(straddle["mid"]):
        return {"half": float("nan"), "full": float("nan"), "half_pct": float("nan"), "full_pct": float("nan")}
    full = (straddle["ask"] - straddle["bid"]) * 100
    prem = straddle["mid"] * 100
    return {"half": full / 2, "full": full, "half_pct": full / 2 / prem * 100, "full_pct": full / prem * 100}


def max_contracts(max_loss_per_contract: float, portfolio: float, risk_pct: float) -> int:
    """Largest whole number of contracts whose combined max loss stays within risk_pct of the portfolio."""
    if not max_loss_per_contract or max_loss_per_contract <= 0 or not portfolio or portfolio <= 0:
        return 0
    return int(math.floor(portfolio * risk_pct / 100 / max_loss_per_contract))


def paper_eligible(spot: float, market_cap, straddle: dict, front: str | None, s) -> tuple[bool, str]:
    """The paper's universe filter. Returns (ok, reason)."""
    if not spot or spot <= s.paper_min_price:
        return False, f"price at or below ${s.paper_min_price:g}"
    if market_cap is not None and not (isinstance(market_cap, float) and math.isnan(market_cap)) \
            and market_cap <= s.paper_min_market_cap:
        return False, f"market cap at or below ${s.paper_min_market_cap / 1e6:,.0f}M"
    if front is None:
        return False, "no expiry 7-45 days after the report"
    if straddle["stale"]:
        return False, "no valid bid/ask on the ATM straddle"
    return True, ""

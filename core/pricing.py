"""Black-Scholes prices, Greeks and implied volatility from the bid/ask mid. Yahoo's IV field is never used."""
from __future__ import annotations

import math

import numpy as np
from scipy.optimize import brentq
from scipy.stats import norm


def _arr(x):
    return np.asarray(x, dtype=float)


def bs_price(S, K, T, r, sigma, kind: str, q: float = 0.0):
    """European option price. Vectorized over S. T <= 0 returns intrinsic value."""
    S, K = _arr(S), float(K)
    intrinsic = np.maximum(S - K, 0) if kind == "C" else np.maximum(K - S, 0)
    if T <= 0:
        return intrinsic
    if sigma <= 0:
        fwd = S * math.exp(-q * T) - K * math.exp(-r * T)
        return np.maximum(fwd, 0) if kind == "C" else np.maximum(-fwd, 0)
    sq = sigma * math.sqrt(T)
    with np.errstate(divide="ignore"):
        d1 = (np.log(S / K) + (r - q + sigma * sigma / 2) * T) / sq
    d2 = d1 - sq
    if kind == "C":
        return S * math.exp(-q * T) * norm.cdf(d1) - K * math.exp(-r * T) * norm.cdf(d2)
    return K * math.exp(-r * T) * norm.cdf(-d2) - S * math.exp(-q * T) * norm.cdf(-d1)


def bs_greeks(S, K, T, r, sigma, kind: str, q: float = 0.0) -> dict:
    """Delta, gamma, vega (per 1 vol point), theta (per calendar day)."""
    if T <= 0 or sigma <= 0:
        itm = (S > K) if kind == "C" else (S < K)
        return {"delta": (1.0 if itm else 0.0) * (1 if kind == "C" else -1), "gamma": 0.0, "vega": 0.0, "theta": 0.0}
    sq = sigma * math.sqrt(T)
    d1 = (math.log(S / K) + (r - q + sigma * sigma / 2) * T) / sq
    d2 = d1 - sq
    pdf = norm.pdf(d1)
    disc_q, disc_r = math.exp(-q * T), math.exp(-r * T)
    gamma = disc_q * pdf / (S * sq)
    vega = S * disc_q * pdf * math.sqrt(T) / 100
    if kind == "C":
        delta = disc_q * norm.cdf(d1)
        theta = (-S * disc_q * pdf * sigma / (2 * math.sqrt(T)) - r * K * disc_r * norm.cdf(d2)
                 + q * S * disc_q * norm.cdf(d1))
    else:
        delta = -disc_q * norm.cdf(-d1)
        theta = (-S * disc_q * pdf * sigma / (2 * math.sqrt(T)) + r * K * disc_r * norm.cdf(-d2)
                 - q * S * disc_q * norm.cdf(-d1))
    return {"delta": delta, "gamma": gamma, "vega": vega, "theta": theta / 365}


def implied_vol(price, S, K, T, r, kind: str, q: float = 0.0, lo: float = 1e-4, hi: float = 6.0) -> float:
    """IV that reproduces `price`; NaN when the price is outside no-arbitrage bounds or inputs are missing."""
    try:
        price, S, K = float(price), float(S), float(K)
    except (TypeError, ValueError):
        return float("nan")
    if not (price > 0 and S > 0 and K > 0 and T > 0) or any(map(math.isnan, (price, S, K))):
        return float("nan")
    f = lambda v: float(bs_price(S, K, T, r, v, kind, q)) - price
    try:
        if f(lo) > 0 or f(hi) < 0:
            return float("nan")
        return brentq(f, lo, hi, xtol=1e-7, maxiter=200)
    except (ValueError, RuntimeError):
        return float("nan")


def _num(x) -> float:
    try:
        x = float(x)
    except (TypeError, ValueError):
        return 0.0
    return 0.0 if math.isnan(x) else x


def quote(bid, ask, last=None) -> dict:
    """Mid, spread % and stale flag for one contract.

    With a two-sided quote, mid = (bid + ask) / 2. Without one, the mid falls back to the last trade and the
    contract is marked stale: still shown, never ranked.
    """
    bid, ask, last = _num(bid), _num(ask), _num(last)
    if bid > 0 and ask > 0 and ask >= bid:
        mid = (bid + ask) / 2
        return {"bid": bid, "ask": ask, "mid": mid, "spread_pct": (ask - bid) / mid * 100, "stale": False}
    return {"bid": bid, "ask": ask, "mid": last if last > 0 else float("nan"), "spread_pct": float("nan"), "stale": True}

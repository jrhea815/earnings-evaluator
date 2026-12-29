"""Price a structure at the reaction session's close, after the IV crush, with realistic fills both ways.

Fills: mid worsened by `fill_share` of each leg's half-spread when entering, and again when exiting (exit spreads
are assumed to match entry spreads in dollars). Commissions per contract per leg, each way.
"""
from __future__ import annotations

import math

import numpy as np

from core.event_vol import sigma_after_crush
from core.pricing import bs_price
from core.structures import Structure


def prices_from_moves(spot: float, moves_pct) -> np.ndarray:
    """Stock prices after signed % moves; a move can't take the price below 0.1% of spot."""
    return spot * np.maximum(1 + np.asarray(moves_pct, dtype=float) / 100, 0.001)


def commissions(st: Structure, per_leg: float) -> float:
    """Per contract, opening and closing every leg."""
    return per_leg * len(st.legs) * 2


def _share(basis: str, fill_share: float) -> float:
    return 0.0 if basis == "mid" else 1.0 if basis == "natural" else fill_share


def exit_cost(st: Structure, share: float) -> float:
    """$ per contract given up when closing: `share` of each leg's half-spread, the same dollars as at entry."""
    return sum(share * (l.ask - l.bid) / 2 for l in st.legs if not l.stale) * 100


def value_after_crush(st: Structure, S, T1: float, time_left: float, event_var: float, r: float,
                      q: float = 0.0, floor_var: float = 0.04) -> np.ndarray | None:
    """Theoretical (mid) value per contract ($) at the reaction close, once event variance has left every leg.

        σ_after = sqrt(max((σ_leg²·T1 − event_var) / T1, 0.04))

    time_left <= 0 (expiry on the reaction day) values every leg at intrinsic. None if a leg has no usable IV.
    """
    S = np.asarray(S, dtype=float)
    total = np.zeros_like(S)
    for l in st.legs:
        if l.iv is None or math.isnan(l.iv):
            return None
        sig = sigma_after_crush(l.iv, T1, event_var, floor_var)
        total += l.qty * bs_price(S, l.strike, time_left, r, sig, l.kind, q)
    return total * 100


def pnl_next_close(st: Structure, S, T1, time_left, event_var, r, q=0.0, basis="fill", fill_share=0.5,
                   commission=0.0, floor_var=0.04):
    """P&L per contract closing at the reaction close: exit value (after the exit fill) minus entry cost."""
    v = value_after_crush(st, S, T1, time_left, event_var, r, q, floor_var)
    if v is None:
        return None
    sh = _share(basis, fill_share)
    return v - exit_cost(st, sh) - st.net(basis, fill_share) - commissions(st, commission)


def pre_event_factors(n: int, pre_sd: float, seed: int) -> np.ndarray:
    """Lognormal price factors for the ordinary drift between the scan and the last close before the report."""
    if not pre_sd or pre_sd <= 0:
        return np.ones(n)
    rng = np.random.default_rng(seed + 1)
    return np.exp(rng.normal(-pre_sd ** 2 / 2, pre_sd, n))


def crossings(x: np.ndarray, y: np.ndarray) -> list[float]:
    """x where y changes sign (linear interpolation)."""
    out = []
    for i in range(len(x) - 1):
        a, b = y[i], y[i + 1]
        if a == 0:
            out.append(float(x[i]))
        elif a * b < 0:
            out.append(float(x[i] + (x[i + 1] - x[i]) * a / (a - b)))
    return out


def reaction_curve(st: Structure, spot: float, T1: float, time_left: float, event_var: float, r: float, cfg,
                   q: float = 0.0, lo_pct: float = -60.0, hi_pct: float = 60.0, n: int = 1201) -> dict:
    """P&L at the reaction close over a grid of stock prices, with fills both ways and commissions."""
    S = np.linspace(spot * (1 + lo_pct / 100), spot * (1 + hi_pct / 100), n)
    S = S[S > 0]
    p = pnl_next_close(st, S, T1, time_left, event_var, r, q, "fill", cfg.fill_share, cfg.commission,
                       cfg.crush_floor_var)
    return {"S": S, "pnl": p}


def evaluate(st: Structure, spot: float, sims_pct, T1: float, time_left: float, event_var: float, r: float, cfg,
             past_moves_pct=(), q: float = 0.0, pre_sd: float = 0.0, past_sameq=None) -> dict | None:
    """Every number a card needs for one structure, per contract, at the assumed fills both ways.

    pre_sd: sd of the ordinary log move between the scan and the last close before the report (0 at the enter-by
    close). Entered at the scan, the position carries that risk too.
    past_sameq: which past moves are from this quarter. Given, the EV range redoes the model's same-quarter test
    in every resample and puts that resample's moves on the scale it supports, like the simulations; so the range
    also carries the doubt about whether this quarter is really different.
    """
    fs, comm, fv = cfg.fill_share, cfg.commission, cfg.crush_floor_var
    sims = np.asarray(sims_pct, dtype=float)
    if not len(sims):
        return None
    S = prices_from_moves(spot, sims) * pre_event_factors(len(sims), pre_sd, cfg.seed)
    value = value_after_crush(st, S, T1, time_left, event_var, r, q, fv)
    if value is None:
        return None
    c = commissions(st, comm)
    pnl = {b: value - exit_cost(st, _share(b, fs)) - st.net(b, fs) - c for b in ("mid", "fill")}
    p = pnl["fill"]
    max_loss, max_profit = st.extremes("fill", fs)
    curve = reaction_curve(st, spot, T1, time_left, event_var, r, cfg, q)
    p5, p95 = np.percentile(sims, [5, 95])
    in_band = (curve["S"] >= spot * (1 + p5 / 100)) & (curve["S"] <= spot * (1 + p95 / 100))
    out = {
        "structure": st.name, "legs": st.describe(), "note": st.note,
        "net_mid": st.net("mid"), "net_fill": st.net("fill", fs), "exit_cost": exit_cost(st, fs),
        "ev_mid": float(pnl["mid"].mean()), "ev_fill": float(p.mean()), "p_profit": float((p > 0).mean()),
        "max_loss": max_loss + c, "max_profit": max_profit - c if math.isfinite(max_profit) else max_profit,
        "commissions": c, "stale": st.stale, "pre_sd": pre_sd,
        "breakevens": crossings(curve["S"], curve["pnl"]),          # at the reaction close, not at expiry
        "best_pnl_5_95": float(curve["pnl"][in_band].max()) if in_band.any() else float("nan"),
        "sim_p5": float(p5), "sim_p95": float(p95),
    }
    out["ev_per_risk"] = out["ev_fill"] / out["max_loss"] if out["max_loss"] > 0 else float("nan")

    past = np.asarray(past_moves_pct, dtype=float)
    if len(past) >= 2:
        rng = np.random.default_rng(cfg.seed)
        # the same drift to the report as the EV: each past move is paired with k drift draws, then averaged
        k = 64 if pre_sd > 0 else 1
        grid = prices_from_moves(spot, past)[:, None] * pre_event_factors(k, pre_sd, cfg.seed)[None, :]
        drift = pre_event_factors(k, pre_sd, cfg.seed)

        def mean_pnl(moves):
            g = prices_from_moves(spot, moves)[:, None] * drift[None, :]
            v = pnl_next_close(st, g.ravel(), T1, time_left, event_var, r, q, "fill", fs, comm, fv)
            return float(v.reshape(len(moves), k).mean(axis=1).mean())

        if past_sameq is None:
            past_pnl = pnl_next_close(st, grid.ravel(), T1, time_left, event_var, r, q, "fill", fs, comm, fv)
            past_pnl = past_pnl.reshape(len(past), k).mean(axis=1)
            evs = np.array([past_pnl[rng.integers(0, len(past), len(past))].mean() for _ in range(cfg.n_boot)])
            past_ev = float(past_pnl.mean())
        else:
            from core.models import seasonal_test
            sq = np.asarray(past_sameq, dtype=bool)

            def scale(i):
                return seasonal_test(past[i], sq[i], cfg.criterion)["scale"]

            evs = []
            for _ in range(cfg.n_boot):
                i = rng.integers(0, len(past), len(past))
                evs.append(mean_pnl(past[i] * scale(i)))
            evs = np.array(evs)
            allx = np.arange(len(past))
            past_ev = mean_pnl(past * scale(allx))
        lo, hi = np.percentile(evs, [5, 95])
        out.update(ev_lo=float(lo), ev_hi=float(hi), thin_edge=bool(lo <= 0), past_ev=past_ev)
    else:
        out.update(ev_lo=float("nan"), ev_hi=float("nan"), thin_edge=True, past_ev=float("nan"))
    return out

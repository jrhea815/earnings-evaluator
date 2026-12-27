"""Price a structure against simulated and past moves: value at the reaction close after the IV crush."""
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


def value_after_crush(st: Structure, S, T1: float, time_left: float, event_var: float, r: float,
                      q: float = 0.0) -> np.ndarray | None:
    """Theoretical value per contract ($) at the reaction close, once event variance has left every leg.

        σ_after = sqrt(max((σ_leg²·T1 − event_var) / T1, 0.04))

    time_left <= 0 (expiry on the reaction day) values every leg at intrinsic.
    Returns None if a leg has no usable IV.
    """
    S = np.asarray(S, dtype=float)
    total = np.zeros_like(S)
    for l in st.legs:
        if l.iv is None or math.isnan(l.iv):
            return None
        sig = sigma_after_crush(l.iv, T1, event_var)
        total += l.qty * bs_price(S, l.strike, time_left, r, sig, l.kind, q)
    return total * 100


def pnl_next_close(st: Structure, S, T1, time_left, event_var, r, q=0.0, basis="fill", fill_share=0.5,
                   commission=0.0):
    v = value_after_crush(st, S, T1, time_left, event_var, r, q)
    if v is None:
        return None
    return v - st.net(basis, fill_share) - commissions(st, commission)


def pre_event_factors(n: int, pre_sd: float, seed: int) -> np.ndarray:
    """Lognormal price factors for the ordinary drift between today and the last close before the report."""
    if not pre_sd or pre_sd <= 0:
        return np.ones(n)
    rng = np.random.default_rng(seed + 1)
    return np.exp(rng.normal(-pre_sd ** 2 / 2, pre_sd, n))


def evaluate(st: Structure, spot: float, sims_pct, T1: float, time_left: float, event_var: float, r: float,
             settings, past_moves_pct=(), sameq_moves_pct=(), q: float = 0.0, pre_sd: float = 0.0) -> dict | None:
    """Every number a card or the deep dive shows for one structure. Dollar figures are per contract.

    Ranking uses the assumed fill (mid worsened by fill_share of the half-spread), never the mid.
    pre_sd: sd of the ordinary log move between today and the report (base vol x sqrt(time)); entered today, the
    position carries that risk too. 0 when the scan runs at the enter-by close.
    """
    fs, comm = settings.fill_share, settings.commission
    sims = np.asarray(sims_pct, dtype=float)
    if not len(sims):
        return None
    pre = pre_event_factors(len(sims), pre_sd, settings.seed)
    S = prices_from_moves(spot, sims) * pre
    value = value_after_crush(st, S, T1, time_left, event_var, r, q)
    if value is None:
        return None
    c = commissions(st, comm)
    pnl = {b: value - st.net(b, fs) - c for b in ("mid", "fill", "natural")}
    p = pnl["fill"]
    expiry = st.payoff_at_expiry(S, "fill", fs) - c

    max_loss, max_profit = st.extremes("fill", fs)
    max_loss_mid, max_profit_mid = st.extremes("mid")
    out = {
        "structure": st.name, "mode": st.mode, "legs": st.describe(), "note": st.note,
        "net_mid": st.net("mid"), "net_fill": st.net("fill", fs), "net_natural": st.net("natural"),
        "ev_mid": float(pnl["mid"].mean()), "ev_fill": float(p.mean()), "ev_natural": float(pnl["natural"].mean()),
        "p_profit": float((p > 0).mean()), "p5": float(np.percentile(p, 5)),
        "ev_expiry": float(expiry.mean()), "p_profit_expiry": float((expiry > 0).mean()),
        "max_loss": max_loss + c, "max_profit": max_profit - c if math.isfinite(max_profit) else max_profit,
        "max_loss_mid": max_loss_mid, "max_profit_mid": max_profit_mid,
        "breakevens": st.breakevens("fill", fs),
        "breakevens_pct": [(b / spot - 1) * 100 for b in st.breakevens("fill", fs)],
        "commissions": c, "stale": st.stale, "pre_sd": pre_sd,
    }
    out["ev_per_risk"] = out["ev_fill"] / out["max_loss"] if out["max_loss"] > 0 else float("nan")

    # bootstrap the past moves for a rough EV range
    past = np.asarray(past_moves_pct, dtype=float)
    if len(past) >= 2:
        rng = np.random.default_rng(settings.seed)
        k = 64 if pre_sd > 0 else 1                       # pre-report drift draws per past move
        grid = prices_from_moves(spot, past)[:, None] * pre_event_factors(k, pre_sd, settings.seed)[None, :]
        past_pnl = pnl_next_close(st, grid.ravel(), T1, time_left, event_var, r, q, "fill", fs, comm)
        past_pnl = past_pnl.reshape(len(past), k).mean(axis=1)
        evs = np.array([past_pnl[rng.integers(0, len(past), len(past))].mean() for _ in range(settings.n_boot)])
        lo, hi = np.percentile(evs, [5, 95])
        out.update(ev_lo=float(lo), ev_hi=float(hi), edge_uncertain=bool(lo <= 0 <= hi))
    else:
        out.update(ev_lo=float("nan"), ev_hi=float("nan"), edge_uncertain=True)

    # replay this quarter's actual past moves through today's trade (not a backtest)
    sq = np.asarray(sameq_moves_pct, dtype=float)
    if len(sq):
        rp = pnl_next_close(st, prices_from_moves(spot, sq), T1, time_left, event_var, r, q, "fill", fs, comm)
        rx = st.payoff_at_expiry(prices_from_moves(spot, sq), "fill", fs) - c
        out.update(replay_moves=sq.tolist(), replay_pnl=rp.tolist(), replay_wins=int((rp > 0).sum()),
                   replay_n=len(sq), replay_expiry_pnl=rx.tolist())
    else:
        out.update(replay_moves=[], replay_pnl=[], replay_wins=0, replay_n=0, replay_expiry_pnl=[])
    return out

"""Payoff curves for charts: P&L at the reaction close after the IV crush, and at expiry, on a price grid."""
from __future__ import annotations

import math

import numpy as np

from core import trading_calendar as tc
from core.evaluate import commissions, pnl_next_close
from core.structures import Leg, Structure


def structure_from_trade(t: dict) -> Structure:
    legs = [Leg(qty=int(l["qty"]), kind=l["kind"], strike=float(l["strike"]), bid=_f(l["bid"]), ask=_f(l["ask"]),
                mid=_f(l["mid"]), stale=bool(l["stale"]), iv=_f(l.get("iv")), oi=int(l.get("oi") or 0))
            for l in t.get("legs_detail") or []]
    return Structure(name=t["structure"], mode=t["mode"], wins_on="", legs=legs, note=t.get("note", ""))


def _f(v) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return float("nan")


def payoff_curves(t: dict, spot: float, T1: float, time_left: float, event_var: float, r: float, q: float,
                  fill_share: float, commission: float, implied_pct: float | None = None, n: int = 161) -> dict:
    """Grid of moves (%), P&L at the reaction close (fill basis, both-way commissions) and at expiry."""
    st = structure_from_trade(t)
    if not st.legs:
        return {}
    strikes = [l.strike for l in st.legs]
    reach = max(abs(k / spot - 1) * 100 for k in strikes)
    past = [abs(m) for m in t.get("replay_moves") or [] if m is not None]
    span = max(reach * 1.6, (implied_pct or 0) * 2.5, max(past, default=0) * 1.15, 4.0)
    span = min(span, 60.0)
    moves = np.linspace(-span, span, n)
    S = spot * (1 + moves / 100)
    comm = commissions(st, commission)
    after = pnl_next_close(st, S, T1, time_left, event_var, r, q, basis="fill", fill_share=fill_share,
                           commission=commission)
    expiry = st.payoff_at_expiry(S, basis="fill", fill_share=fill_share) - comm
    return {"moves": moves.tolist(), "prices": S.tolist(),
            "after": after.tolist() if after is not None else None, "expiry": expiry.tolist()}


def paper_time_left(paper: dict, reaction_date) -> float:
    """Years from the paper's exit (t+1, or the reaction day if later) to the front expiry."""
    if paper.get("time_left") is not None:
        return float(paper["time_left"])
    exit_day = paper.get("exit_date")
    if not exit_day or not paper.get("front"):
        return float("nan")
    import pandas as pd
    return tc.year_fraction(max(pd.Timestamp(reaction_date), pd.Timestamp(exit_day)), paper["front"])

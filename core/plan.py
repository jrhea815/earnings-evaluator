"""Action plan for one structure: price levels on reaction day, exit rules compared, schedule, chart context, sizing.

Every line is a rule applied to the model's numbers. It is not advice and never places an order.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from core import trading_calendar as tc
from core.paper import max_contracts
from core.payoff import payoff_curves
from core.technicals import strike_context

GAP_NOTE = ("Most of this trade's risk arrives in one overnight gap after the report. A stop-loss order cannot fill "
            "until the market reopens, so it will not cap a gap loss; the defined max loss and your position size do.")


def _crossings(x: np.ndarray, y: np.ndarray, level: float) -> list[float]:
    d = y - level
    out = []
    for i in range(len(x) - 1):
        if d[i] == 0:
            out.append(float(x[i]))
        elif d[i] * d[i + 1] < 0:
            out.append(float(x[i] + (x[i + 1] - x[i]) * d[i] / (d[i] - d[i + 1])))
    return out


def price_levels(t: dict, res: dict, s, curves: dict | None = None) -> list[dict]:
    """Reaction-day closing prices where the trade reaches each P&L level (after the IV crush, at your fill)."""
    spot = res["spot"]
    if curves is None:
        curves = payoff_curves(t, spot, res["T1"], res.get("time_left") or 0, (res.get("event") or {}).get("event_var") or 0,
                               res.get("risk_free") or s.risk_free, res.get("dividend_yield") or 0, s.fill_share,
                               s.commission, res.get("implied_abs_pct"), n=1201)
    if not curves or curves.get("after") is None:
        return []
    mv, pnl = np.asarray(curves["moves"]), np.asarray(curves["after"])
    top, bottom = float(pnl.max()), float(pnl.min())
    credit = t["net_fill"] < 0
    targets = []
    for share, label in ((0.75, "75% of max profit"), (0.5, "50% of max profit"), (0.25, "25% of max profit")):
        if top > 0 and math.isfinite(top):
            targets.append((share * top, label))
    targets.append((0.0, "break even"))
    for share, label in ((0.5, "half the max loss"), (0.9, "near max loss")):
        if bottom < 0:
            targets.append((share * bottom, label))
    rows = []
    for level, label in targets:
        xs = _crossings(mv, pnl, level)
        if not xs:
            continue
        lo = max([x for x in xs if x <= 0], default=None)
        hi = min([x for x in xs if x >= 0], default=None)
        if credit:
            cond = "closes between" if level >= 0 else "closes beyond"
        else:
            cond = "closes beyond" if level >= 0 else "closes between"
        rows.append({"label": label, "pnl": level, "condition": cond,
                     "low_pct": lo, "high_pct": hi,
                     "low_price": spot * (1 + lo / 100) if lo is not None else None,
                     "high_price": spot * (1 + hi / 100) if hi is not None else None})
    return rows


def schedule(res: dict, t: dict) -> list[dict]:
    rep = res.get("report") or {}
    out = []
    if res.get("enter_by"):
        out.append({"when": res["enter_by"], "what": "Last chance to open (close of the session before the news)"})
    if rep.get("report_date"):
        out.append({"when": rep["report_date"], "what": f"Report {rep.get('assumed_session') or ''}".strip()})
    if rep.get("reaction_date"):
        out.append({"when": tc.session_close(rep["reaction_date"]).isoformat(),
                    "what": "Reaction close: the plan's exit, after the IV crush (all EVs assume this exit)"})
    if res.get("expiry1"):
        out.append({"when": res["expiry1"], "what": "Expiry: holding past the reaction close keeps gap and pin risk"})
    return out


def exit_rules(t: dict) -> list[dict]:
    return [
        {"rule": "Close at the reaction close", "ev": t.get("ev_fill"), "p_profit": t.get("p_profit"),
         "note": "The base plan. IV has crushed; most of the premium is already captured or lost."},
        {"rule": "Hold to expiry", "ev": t.get("ev_expiry"), "p_profit": t.get("p_profit_expiry"),
         "note": "Ignores any further move after the reaction day, so treat it as optimistic."},
    ]


def action_plan(t: dict, res: dict, s) -> dict:
    tech = res.get("technicals") or {}
    lines = strike_context(t.get("legs_detail") or [], tech, res["spot"])
    n = max_contracts(t.get("max_loss"), s.portfolio_size, s.risk_pct)
    return {"levels": price_levels(t, res, s), "schedule": schedule(res, t), "rules": exit_rules(t),
            "strike_context": lines, "technicals": tech, "gap_note": GAP_NOTE,
            "sizing": {"max_contracts": n, "portfolio": s.portfolio_size, "risk_pct": s.risk_pct,
                       "max_loss": t.get("max_loss")}}

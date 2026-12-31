"""One ticker, start to finish: past moves -> confirmed report -> implied move -> model -> structures -> EV -> chart
-> exit plan. Every rule it fails is recorded by name; the first failure is why the name was skipped.

Takes any provider implementing providers.base.MarketData, so tests can pass a mock. Never raises for data problems.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from config import size_bucket
from core import chart as chartmod
from core import exitplan
from core import trading_calendar as tc
from core.earnings import build_history, realized_vol, reconcile_report, report_session, usual_session
from core.evaluate import evaluate, reaction_curve
from core.event_vol import atm_snapshot, expiries_covering, isolate_event
from core.models import expected_move
from core.structures import build_structures, candidates

# rules in the order they are applied; counts on the page use these names
R_DATA = "data available"
R_CONFIRMED = "report date or session not confirmed"
R_PRICE = "stock price"
R_HISTORY = "8+ past moves"
R_IMPLIED = "implied move"
R_LIQUID = "liquidity"
R_WINDOW = "entry window open"
R_FITS = "a structure fits"
R_QUOTES = "live quotes"
R_EV = "positive EV"
R_CHART = "chart supports it"
RULES = [R_DATA, R_CONFIRMED, R_PRICE, R_HISTORY, R_IMPLIED, R_LIQUID, R_WINDOW, R_FITS, R_QUOTES, R_EV, R_CHART]


class Skip(Exception):
    def __init__(self, rule: str, why: str):
        super().__init__(why)
        self.rule, self.why = rule, why


def _leg_dict(l):
    return {"qty": l.qty, "kind": l.kind, "strike": l.strike, "bid": l.bid, "ask": l.ask, "mid": l.mid, "iv": l.iv,
            "oi": l.oi}


def analyze_ticker(row: dict, provider, cfg, as_of=None, now=None) -> dict:
    """row: ticker, company, report_date, when, market_cap. Returns {ticker, ..., skip: {rule, why} | None,
    card: {...} | None}."""
    as_of = pd.Timestamp(as_of).normalize() if as_of is not None else tc.today_et()
    now = pd.Timestamp(now) if now is not None else pd.Timestamp.now(tz=tc.ET)
    res = {"ticker": row["ticker"], "company": row.get("company", ""), "market_cap": row.get("market_cap"),
           "skip": None, "card": None, "cards": [], "problems": []}
    try:
        _run(row, provider, cfg, as_of, now, res)
    except Skip as s:
        res["skip"] = {"rule": s.rule, "why": s.why}
    except Exception as exc:                    # one bad ticker never stops a scan
        res["skip"] = {"rule": R_DATA, "why": f"{type(exc).__name__}: {str(exc)[:160]}"}
    return res


def _run(row, provider, cfg, as_of, now, res):
    from providers.base import DataError
    tkr = row["ticker"]
    report_day = pd.Timestamp(row["report_date"]).normalize()

    # ---- past reports and prices
    try:
        ed = provider.earnings_dates(tkr, limit=cfg.lookback_years * 4 + 8)
    except DataError as e:
        raise Skip(R_DATA, str(e))
    past = [t for t in ed.index if t.normalize() < report_day]
    if not past:
        raise Skip(R_HISTORY, "no past reports")
    start = max(min(past), as_of - pd.DateOffset(years=cfg.lookback_years)) - pd.Timedelta(days=400)
    try:
        prices = provider.history(tkr, start, as_of + pd.Timedelta(days=1))
    except DataError as e:
        raise Skip(R_DATA, str(e))
    prices = prices[prices.index <= as_of + pd.Timedelta(days=1)]

    # ---- the upcoming report must be confirmed
    usual = usual_session(report_session(t) for t in past)
    try:
        ydate = provider.next_earnings(tkr).get("date")
    except DataError as e:
        ydate = None
        res["problems"].append(str(e))
    rep = reconcile_report(report_day, row.get("when", "unknown"), ydate, usual)
    # enter by 15 minutes before the last close before the news (3:45 PM on a normal day), like every exit time
    rep["enter_by"] = rep["enter_by"] - pd.Timedelta(minutes=cfg.exit_before_close_min)
    res["report"] = {"date": str(rep["report_date"].date()), "session": rep["assumed_session"],
                     "reaction_date": str(rep["reaction_date"].date()), "enter_by": rep["enter_by"].isoformat(),
                     "flags": rep["flags"]}
    if not rep["confirmed"]:
        raise Skip(R_CONFIRMED, "; ".join(rep["flags"]))

    hist = build_history(list(ed.index), prices, report_day, cfg.lookback_years, cfg.sameq_window_days, as_of=as_of)
    res["n_moves"] = int(len(hist))
    res["methods"] = hist["method"].value_counts().to_dict() if len(hist) else {}

    # ---- spot
    try:
        spot = float(provider.spot(tkr))
    except DataError as e:
        res["problems"].append(str(e))
        spot = float(prices["Close"].iloc[-1])
    res["spot"] = spot
    if spot < cfg.min_price:
        raise Skip(R_PRICE, f"price {spot:.2f} below ${cfg.min_price:g}")
    if len(hist) < cfg.min_moves:
        raise Skip(R_HISTORY, f"only {len(hist)} past moves")

    # ---- implied move: first expiry covering the reaction (T1) and the next one (T2)
    try:
        exps = provider.expirations(tkr)
    except DataError as e:
        raise Skip(R_DATA, str(e))
    covering = expiries_covering(exps, rep["reaction_date"])
    if not covering:
        raise Skip(R_IMPLIED, "no expiry covers the reaction session")
    q = provider.dividend_yield(tkr) if hasattr(provider, "dividend_yield") else 0.0
    r = cfg.risk_free
    e1 = calls1 = puts1 = atm1 = T1 = None
    for i, e in enumerate(covering[:3]):
        T = tc.year_fraction(as_of, e)
        if T <= 0:
            continue
        try:
            c1, p1 = provider.chain(tkr, e)
        except DataError as err:
            res["problems"].append(str(err))
            continue
        snap = atm_snapshot(c1, p1, spot, T, r, q)
        if snap is not None:
            e1, T1, calls1, puts1, atm1 = e, T, c1, p1, snap
            covering = covering[i:]
            break
    if atm1 is None:
        raise Skip(R_IMPLIED, "no usable option chain covering the report")
    atm2 = T2 = e2 = None
    for e in covering[1:4]:
        try:
            c2, p2 = provider.chain(tkr, e)
        except DataError:
            continue
        snap = atm_snapshot(c2, p2, spot, tc.year_fraction(as_of, e), r, q)
        if snap and not math.isnan(snap["iv"]):
            atm2, e2, T2 = snap, e, tc.year_fraction(as_of, e)
            break
    react_dates = pd.to_datetime(hist["reaction_date"]) if len(hist) else []
    rv = realized_vol(prices, react_dates, cfg.rv_window, as_of=as_of)
    ev = isolate_event(atm1["iv"], T1, atm2["iv"] if atm2 else None, T2, rv=rv)   # no straddle fallback: skip
    if not ev["method"]:
        raise Skip(R_IMPLIED, "event variance not positive with term structure or realized vol")
    implied = ev["implied_abs_move"]
    res.update(expiry=e1, implied_pct=implied * 100, implied_method=ev["method"],
               straddle_pct=atm1["straddle"] / spot * 100 if atm1.get("straddle") else float("nan"),
               atm_spread_pct=atm1["spread_pct"], atm_oi=atm1["oi"])

    # ---- liquidity
    if atm1.get("iv_source") != "two-sided quotes" or math.isnan(atm1["spread_pct"]):
        raise Skip(R_LIQUID, "no live two-sided at-the-money quote")
    if not (atm1["spread_pct"] <= cfg.max_atm_spread_pct and atm1["oi"] >= cfg.min_atm_oi):
        raise Skip(R_LIQUID, f"ATM spread {atm1['spread_pct']:.0f}% of mid, open interest {atm1['oi']}")

    # ---- entry window
    if now >= rep["enter_by"]:
        raise Skip(R_WINDOW, f"enter-by time {exitplan.fmt_time(rep['enter_by'])} has passed")

    # ---- model and which structures to price
    moves = hist["move"].to_numpy(float)
    m = expected_move(moves, hist["same_quarter"].to_numpy(bool), implied * 100, cfg.criterion, cfg.n_sims, cfg.seed,
                      cfg.min_moves)
    if m["status"] != "ok":
        raise Skip(R_HISTORY, m["status"])
    ratio = implied * 100 / m["expected_abs"] if m["expected_abs"] else float("nan")
    res.update(expected_pct=m["expected_abs"], p_up=m["p_up"], ratio=ratio, best_model=m.get("best"),
               seasonal=bool(m.get("seasonal", {}).get("supported")))
    names = candidates(ratio, m["p_up"], cfg)
    if not names:
        raise Skip(R_FITS, f"implied / expected {ratio:.2f} and P(up) {m['p_up']:.0%}: no structure applies")

    sts, probs = build_structures(calls1, puts1, spot, implied, T1, r, cfg, names, q)
    res["problems"] += probs
    if not sts:
        raise Skip(R_QUOTES, "; ".join(probs) or "no structure could be built")

    # ---- EV, chart, plan for each structure
    time_left = tc.year_fraction(rep["reaction_date"], e1)
    base_vol = ev["base_vol"] if not math.isnan(ev["base_vol"]) else rv
    pre_T = max(tc.year_fraction(as_of, tc.base_session(rep["reaction_date"])), 0.0)
    pre_sd = base_vol * math.sqrt(pre_T) if base_vol and not math.isnan(base_vol) else 0.0
    ch = chartmod.analyze(prices, cfg, as_of)
    res["chart"] = _chart_summary(ch)
    priced, ev_fail, chart_fail = [], [], []
    for st in sts:
        out = evaluate(st, spot, m["sims"], T1, time_left, ev["event_var"], r, cfg, past_moves_pct=moves, past_sameq=hist["same_quarter"].to_numpy(bool), q=q,
                       pre_sd=pre_sd)
        if out is None:
            continue
        if not out["ev_fill"] > 0:
            ev_fail.append(f"{st.name} {st.note}".strip() + f" EV {out['ev_fill']:+.0f}")
            continue
        cc = chartmod.check(st.name, spot, out["breakevens"], st.legs, ch, cfg)
        if not cc["ok"]:
            chart_fail.append(f"{st.name}: {cc['reason']}")
            continue
        priced.append((st, out, cc))
    if not priced and not chart_fail:
        raise Skip(R_EV, "; ".join(ev_fail) or "no structure has positive EV")
    if not priced:
        raise Skip(R_CHART, "; ".join(dict.fromkeys(chart_fail)))

    priced.sort(key=lambda x: (x[1]["thin_edge"], -x[1]["ev_per_risk"]))
    best: dict[tuple, tuple] = {}                    # the best passing structure of each size and type
    for p in priced:
        best.setdefault((size_bucket(p[1]["max_loss"]), p[0].name), p)
    ctx = dict(tkr=tkr, res=res, rep=rep, spot=spot, T1=T1, time_left=time_left, ev=ev, r=r, q=q, cfg=cfg, ch=ch,
               implied=implied, e1=e1, m=m, ratio=ratio, hist=hist, pre_sd=pre_sd,
               series=chartmod.series(prices, as_of))
    res["cards"] = [_card(st, out, cc, **ctx) for st, out, cc in best.values()]
    res["card"] = res["cards"][0]                    # the ticker's best overall


def _card(st, out, cc, *, tkr, res, rep, spot, T1, time_left, ev, r, q, cfg, ch, implied, e1, m, ratio, hist,
          pre_sd, series) -> dict:
    curve = reaction_curve(st, spot, T1, time_left, ev["event_var"], r, cfg, q)
    plan = exitplan.build(st, out, ch, {"spot": spot, "implied_move": implied, "reaction_date": rep["reaction_date"],
                                        "expiry": pd.Timestamp(e1), "T1": T1, "time_left": time_left,
                                        "event_var": ev["event_var"], "r": r, "q": q, "curve": curve,
                                        "chart_check": cc}, cfg)
    wide = max((l.ask - l.bid) / l.mid * 100 for l in st.legs if l.mid > 0) > cfg.wide_spread_pct
    return {
        "ticker": tkr, "size": size_bucket(out["max_loss"]), "company": res["company"], "structure": st.name, "note": st.note,
        "legs": [_leg_dict(l) for l in st.legs], "expiry": e1, "report": res["report"],
        "enter_by": rep["enter_by"].isoformat(), "spot": spot,
        "net_fill": out["net_fill"], "net_mid": out["net_mid"], "max_loss": out["max_loss"],
        "max_profit": out["max_profit"], "ev": out["ev_fill"], "ev_mid": out["ev_mid"],
        "ev_per_risk": out["ev_per_risk"], "p_profit": out["p_profit"], "ev_lo": out["ev_lo"], "ev_hi": out["ev_hi"],
        "thin_edge": out["thin_edge"], "breakevens": out["breakevens"], "commissions": out["commissions"],
        "implied_pct": implied * 100, "implied_method": ev["method"], "straddle_pct": res["straddle_pct"],
        "expected_pct": m["expected_abs"], "p_up": m["p_up"], "ratio": ratio, "n_moves": len(hist),
        "seasonal": _seasonal(m, hist),
        "why": f"Options price a {implied * 100:.1f}% move; the model expects {m['expected_abs']:.1f}%.",
        "chart_text": cc["text"], "wide_spreads": bool(wide), "plan": _plan_json(plan),
        "chart_levels": res["chart"], "pre_sd": pre_sd, "chart_series": series,
        "targets": [list(z) for z in plan["take_profit"]["zones"]], "stops": _stops(plan, cc),
    }


def _seasonal(m: dict, hist) -> dict:
    """The same-quarter finding the simulations use: scale 1.0 unless AICc prefers this quarter's own size."""
    s = m.get("seasonal") or {}
    return {"supported": bool(s.get("supported")), "scale": float(s.get("scale", 1.0)),
            "sameq_avg": s.get("b_sameq"), "other_avg": s.get("b_other"),
            "n_sameq": int(hist["same_quarter"].sum()) if "same_quarter" in hist else 0}


def _stops(plan: dict, cc: dict) -> list[dict]:
    """Stock prices that end the trade early, for the chart: the bounce stop, or the condor's hard levels."""
    out = []
    h = plan["hold"]
    if h.get("allowed") and h.get("stop") is not None:
        out.append({"price": h["stop"], "label": "Bounce stop"})
    for k, lab in (("support", "Out below"), ("resistance", "Out above")):
        if cc.get(k):
            out.append({"price": cc[k]["price"], "label": lab})
    return out


def _chart_summary(ch: dict) -> dict:
    if ch.get("status") != "ok":
        return {"status": ch.get("status")}
    return {"status": "ok", "trend": ch["trend"], "atr": ch["atr"], "sma": ch["sma"],
            "levels": [{k: l[k] for k in ("price", "kind", "label", "hard", "why")} for l in ch["levels"]]}


def _plan_json(plan: dict) -> dict:
    iso = lambda t: pd.Timestamp(t).isoformat() if t is not None else None
    s = plan["schedule"]
    hold = {k: v for k, v in plan["hold"].items() if k in ("allowed", "reason", "stop", "gain", "loss")}
    for k in ("level", "target"):
        lv = plan["hold"].get(k)
        hold[k] = {"price": lv["price"], "label": lv["label"]} if lv else None
    return {"lines": [list(x) for x in plan["lines"]], "notes": plan["notes"],
            "take_profit": {k: plan["take_profit"][k] for k in ("pnl", "how", "limit", "verb", "zones", "text")},
            "no_movement": {"band": plan["no_movement"]["band"], "action": plan["no_movement"]["action"],
                            "at": iso(plan["no_movement"]["at"])},
            "hold": hold, "place": iso(s["place"]), "check": iso(s["check"]), "final_exit": iso(s["final"]),
            "hold_final_exit": iso(s["hold_final"]) if hold["allowed"] else None,
            "last_exit": iso(plan["last_exit"]), "reaction_day": str(tc.to_date(s["reaction_day"])),
            "times": [iso(t) for t in plan["times"]]}

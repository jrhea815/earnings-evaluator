"""The per-ticker pipeline: history -> upcoming report -> isolated implied move -> model -> structures -> numbers.

Takes any provider implementing providers.base.MarketData, so tests can pass a mock.
Returns a JSON-friendly dict (see core.snapshot) plus the candidate fields ranking needs.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from core import trading_calendar as tc
from core.earnings import build_history, reconcile_report, realized_vol, report_session, summarize, usual_session
from core.evaluate import evaluate
from core.event_vol import atm_snapshot, expiries_covering, isolate_event
from core.models import expected_move
from core.ranking import liquidity_tier, ratios
from core.structures import build_structures

CHAIN_KEEP_PCT = 20      # keep strikes within this % of spot in the snapshot


def _leg_dict(l):
    return {"qty": l.qty, "kind": l.kind, "strike": l.strike, "bid": l.bid, "ask": l.ask, "mid": l.mid,
            "stale": l.stale, "iv": l.iv, "oi": l.oi}


def _trim_chain(df: pd.DataFrame, spot: float) -> list[dict]:
    keep = df[df["strike"].between(spot * (1 - CHAIN_KEEP_PCT / 100), spot * (1 + CHAIN_KEEP_PCT / 100))]
    return keep.to_dict("records")


def sim_histogram(sims: np.ndarray, bins: int = 40) -> dict:
    if not len(sims):
        return {}
    lo, hi = np.percentile(sims, [0.5, 99.5])
    counts, edges = np.histogram(np.clip(sims, lo, hi), bins=bins, range=(lo, hi), density=True)
    return {"density": counts.tolist(), "edges": edges.tolist()}


def analyze_ticker(row: dict, provider, s, as_of: pd.Timestamp | None = None, now: pd.Timestamp | None = None,
                   context: dict | None = None) -> dict:
    """row: one calendar row (ticker, company, report_date, when, market_cap, ...).
    context: scan-wide inputs (vix, iv_history, straddle_log, direction model), all optional.

    Never raises for data problems: they land in result["error"] / result["problems"].
    """
    context = context or {}
    as_of = pd.Timestamp(as_of).normalize() if as_of is not None else tc.today_et()
    now = pd.Timestamp(now) if now is not None else pd.Timestamp.now(tz=tc.ET)
    tkr = row["ticker"]
    res = {"ticker": tkr, "company": row.get("company", ""), "market_cap": row.get("market_cap"),
           "calendar_source": row.get("source", ""), "error": None, "problems": [], "trades": []}
    work: dict = {}
    try:
        _analyze(row, provider, s, as_of, now, res, work)
    except Exception as exc:          # one bad ticker never stops a scan
        res["error"] = res["error"] or f"{type(exc).__name__}: {str(exc)[:160]}"
    if "prices" in work and "rep" in work:
        try:
            from core.direction import predict_for_ticker
            res["direction"] = predict_for_ticker(context.get("direction_model"), work, context, as_of)
        except Exception as exc:
            res["problems"].append(f"direction model: {type(exc).__name__}: {str(exc)[:100]}")
    if "exps" in work and res.get("spot"):
        try:
            res["paper"] = paper_block(row, provider, s, as_of, res, work, context)
        except Exception as exc:
            res["paper"] = {"eligible": False, "reason": f"{type(exc).__name__}: {str(exc)[:120]}"}
    return res


def _analyze(row, provider, s, as_of, now, res, work):
    from providers.base import DataError
    tkr = row["ticker"]
    report_day = pd.Timestamp(row["report_date"]).normalize()

    # ---------------- past reports and prices
    try:
        ed = provider.earnings_dates(tkr, limit=s.lookback_years * 4 + 8)
        report_times = list(ed.index)
        eps_hist = ed
    except DataError as e:
        res["error"] = str(e)
        return
    past = [t for t in report_times if t.normalize() < report_day]
    if not past:
        res["error"] = "no past reports"
        return
    start = max(min(past), as_of - pd.DateOffset(years=s.lookback_years)) - pd.Timedelta(days=60)
    try:
        prices = provider.history(tkr, start, as_of + pd.Timedelta(days=1))
    except DataError as e:
        res["error"] = str(e)
        return
    hist = build_history(report_times, prices, report_day, s.lookback_years, s.sameq_window_days, as_of=as_of)
    summ = summarize(hist, s.big_move_pct)
    price = float(prices["Close"].iloc[-1])
    res.update(price_close=price, summary=summ, n_moves=summ["n_moves"],
               history=hist.assign(date=hist["date"].astype(str), base_date=hist["base_date"].astype(str),
                                   reaction_date=hist["reaction_date"].astype(str)).to_dict("records"))
    work.update(prices=prices, hist=hist, eps=eps_hist)
    res["eps_history"] = _eps_rows(eps_hist, report_day)
    res["runup"] = runup(prices, as_of)
    try:
        from core.technicals import technicals
        res["technicals"] = technicals(prices, as_of)
    except Exception as exc:
        res["technicals"] = {"status": f"failed: {type(exc).__name__}"}

    # ---------------- the upcoming report
    usual = usual_session(report_session(t) for t in past)
    try:
        y = provider.next_earnings(tkr)
        ydate = y.get("date")
    except DataError as e:
        ydate = None
        res["problems"].append(str(e))
    rep = reconcile_report(report_day, row.get("when", "unknown"), ydate, usual)
    res["report"] = {**rep, "report_date": str(rep["report_date"].date()), "reaction_date": str(rep["reaction_date"].date()),
                     "enter_by": rep["enter_by"].isoformat(), "usual_session": usual}
    res["enter_by"] = rep["enter_by"].isoformat()
    work["rep"] = rep

    # ---------------- spot and options
    try:
        spot = float(provider.spot(tkr))
    except DataError as e:
        res["problems"].append(str(e))
        spot = price
    res["spot"] = spot
    if spot < s.min_price:
        res["error"] = f"price below ${s.min_price:g}"
        return
    try:
        exps = provider.expirations(tkr)
    except DataError as e:
        res["error"] = str(e)
        return
    work["exps"] = exps
    covering = expiries_covering(exps, rep["reaction_date"])
    if not covering:
        res["error"] = "no expiry covers the reaction session"
        return
    q = provider.dividend_yield(tkr) if hasattr(provider, "dividend_yield") else 0.0
    r = s.risk_free
    # first covering expiry with a usable chain (Yahoo sometimes returns an empty one)
    e1 = calls1 = puts1 = atm1 = None
    for i_exp, e in enumerate(covering[:3]):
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
            covering = covering[i_exp:]
            break
    if atm1 is None:
        res["error"] = "no usable option chain for the expiries covering the report"
        return
    if atm1["iv_source"] != "two-sided quotes":
        res["problems"].append(f"ATM IV from {atm1['iv_source']}")
    from core.event_vol import MAX_STRIKE_GAP_PCT
    if atm1["strike_gap_pct"] > MAX_STRIKE_GAP_PCT:
        res["problems"].append(f"nearest strike ({atm1['strike']:g}) is {atm1['strike_gap_pct']:.1f}% from the stock")
    atm2, e2, T2 = None, None, None
    for e in covering[1:4]:                      # next *usable* expiry
        try:
            c2, p2 = provider.chain(tkr, e)
        except DataError:
            continue
        snap = atm_snapshot(c2, p2, spot, tc.year_fraction(as_of, e), r, q)
        if snap and not math.isnan(snap["iv"]):
            atm2, e2, T2 = snap, e, tc.year_fraction(as_of, e)
            break
    react_dates = pd.to_datetime(hist["reaction_date"]) if len(hist) else []
    rv = realized_vol(prices, react_dates, s.rv_window, as_of=as_of)
    ev = isolate_event(atm1["iv"], T1, atm2["iv"] if atm2 else None, T2, rv=rv, straddle=atm1["straddle"], spot=spot)
    res.update(expiry1=e1, T1=T1, expiry2=e2, T2=T2, atm1=atm1, atm2=atm2, rv=rv, event=ev, dividend_yield=q,
               risk_free=r, chain1={"expiry": e1, "calls": _trim_chain(calls1, spot), "puts": _trim_chain(puts1, spot)})
    res["tier"] = liquidity_tier(atm1["spread_pct"], atm1["oi"], s)
    implied_pct = ev["implied_abs_move"] * 100 if ev["method"] else float("nan")
    res["implied_abs_pct"] = implied_pct
    res["straddle_pct"] = ev["straddle_move"] * 100

    # ---------------- model layer
    moves = hist["move"].to_numpy(float) if len(hist) else np.array([])
    sq_mask = hist["same_quarter"].to_numpy(bool) if len(hist) else np.array([], bool)
    m = expected_move(moves, sq_mask, implied_pct, s.criterion, s.n_sims, s.seed, s.min_moves)
    work["model"] = m
    res["model_ok"] = m["status"] == "ok"
    res["model"] = {k: v for k, v in m.items() if k not in ("fits", "sims")}
    res["model"]["histogram"] = sim_histogram(m["sims"])
    res["model"]["pdfs"] = _pdf_curves(m)
    if not res["model_ok"]:
        res["expected_abs_pct"] = float("nan")
        res["p_exceed"] = float("nan")
        res["p_up"] = float("nan")
        res.update(ratios(implied_pct, float("nan"), summ["sameq_avg_abs"], s))
        return
    res.update(expected_abs_pct=m["expected_abs"], p_exceed=m["p_exceed"], p_up=m["p_up"])
    res.update(ratios(implied_pct, m["expected_abs"], summ["sameq_avg_abs"], s))

    # ---------------- structures, valued at the reaction close after the crush
    if not ev["method"] or math.isnan(implied_pct):
        res["problems"].append("no implied move, so no structures")
        return
    time_left = tc.year_fraction(rep["reaction_date"], e1)
    res["time_left"] = time_left
    sts = build_structures(calls1, puts1, spot, ev["implied_abs_move"], T1, r, s, p_up=m["p_up"], q=q)
    sq_moves = moves[sq_mask]
    # ordinary volatility between today and the last close before the report
    base_vol = ev["base_vol"] if ev["base_vol"] and not math.isnan(ev["base_vol"]) else rv
    pre_T = max(tc.year_fraction(as_of, tc.base_session(rep["reaction_date"])), 0.0)
    pre_sd = base_vol * math.sqrt(pre_T) if base_vol and not math.isnan(base_vol) else 0.0
    res["pre_event"] = {"days": round(pre_T * 365), "sd": pre_sd, "base_vol": base_vol}
    for st in sts:
        out = evaluate(st, spot, m["sims"], T1, time_left, ev["event_var"], r, s, past_moves_pct=moves,
                       sameq_moves_pct=sq_moves, q=q, pre_sd=pre_sd)
        if out:
            out["legs_detail"] = [_leg_dict(l) for l in st.legs]
            res["trades"].append(out)


def paper_block(row, provider, s, as_of, res, work, context) -> dict:
    """The paper's eight features, its universe filter, straddle quotes and the defined-risk iron butterfly."""
    from core import paper
    from core.event_vol import isolate_event as _iso
    rep, exps, spot = work["rep"], work["exps"], res["spot"]
    r, q = s.risk_free, res.get("dividend_yield", 0.0) or 0.0
    front, nxt = paper.paper_expiries(exps, rep["report_date"], s.paper_min_days, s.paper_max_days)
    out = {"front": front, "next": nxt}
    if front is None:
        out.update(eligible=False, reason="no expiry 7-45 days after the report")
        return out
    Tf = tc.year_fraction(as_of, front)
    cf, pf = provider.chain(res["ticker"], front)
    snap_f = atm_snapshot(cf, pf, spot, Tf, r, q)
    chains, snap_n, Tn = [(cf, pf)], None, None
    if nxt:
        try:
            cn, pn = provider.chain(res["ticker"], nxt)
            Tn = tc.year_fraction(as_of, nxt)
            snap_n = atm_snapshot(cn, pn, spot, Tn, r, q)
            chains.append((cn, pn))
        except Exception as exc:
            res["problems"].append(f"paper next expiry: {exc}")
    strad = paper.straddle_quote(cf, pf, snap_f["strike"]) if snap_f else {"stale": True, "mid": float("nan"),
                                                                           "bid": float("nan"), "ask": float("nan"),
                                                                           "spread_pct": float("nan")}
    rv20 = paper.realized_vol_20(work["prices"], as_of)
    iv_now = paper.iv30([(Tf, snap_f["iv"] if snap_f else float("nan")),
                         (Tn or 0, snap_n["iv"] if snap_n else float("nan"))])
    feats = paper.features(snap_f, snap_n, strad, spot, rv20, context.get("vix", float("nan")), chains,
                           paper.iv_change_5(context.get("iv_history"), res["ticker"], as_of, iv_now),
                           paper.ivrv_gap(context.get("straddle_log"), res["ticker"], rep["report_date"]))
    ok, why = paper.paper_eligible(spot, row.get("market_cap"), strad, front, s)
    out.update(eligible=ok, reason=why, features=feats, iv30=iv_now, straddle=strad, strike=snap_f["strike"] if snap_f else None,
               atm_front=snap_f, atm_next=snap_n, costs=paper.cost_impact(strad), T_front=Tf)
    # defined-risk version of the trade: iron butterfly on the paper's front expiry
    m = work.get("model")
    if snap_f and m and m.get("status") == "ok":
        ev = _iso(snap_f["iv"], Tf, snap_n["iv"] if snap_n else None, Tn, rv=res.get("rv"),
                  straddle=snap_f["straddle"], spot=spot)
        if ev["method"]:
            flies = [st for st in build_structures(cf, pf, spot, ev["implied_abs_move"], Tf, r, s, q=q)
                     if st.name == "Iron butterfly"]
            if flies:
                react = rep["reaction_date"]
                exit_day = tc.next_session(rep["report_date"])            # the paper closes at t+1
                out["exit_date"] = str(exit_day.date())
                tl = tc.year_fraction(max(react, exit_day), front)
                out["time_left"] = tl
                pre = res.get("pre_event", {}).get("sd", 0.0)
                hist = work["hist"]
                moves = hist["move"].to_numpy(float) if len(hist) else np.array([])
                sq = hist.loc[hist["same_quarter"], "move"].to_numpy(float) if len(hist) else np.array([])
                t = evaluate(flies[0], spot, m["sims"], Tf, tl, ev["event_var"], r, s, past_moves_pct=moves,
                             sameq_moves_pct=sq, q=q, pre_sd=pre)
                if t:
                    t["legs_detail"] = [_leg_dict(l) for l in flies[0].legs]
                    out["trade"] = t
                    out["event"] = ev
                    out["max_contracts"] = paper.max_contracts(t["max_loss"], s.portfolio_size, s.risk_pct)
    return out


def runup(prices: pd.DataFrame, as_of, spy: pd.DataFrame | None = None) -> dict:
    """5, 10 and 20-session change into the report (raw; vs SPY is added by the caller when available)."""
    c = prices["Close"][prices.index <= pd.Timestamp(as_of)]
    out = {}
    for n in (5, 10, 20):
        out[f"chg{n}"] = float((c.iloc[-1] / c.iloc[-1 - n] - 1) * 100) if len(c) > n else float("nan")
    return out


def _eps_rows(ed: pd.DataFrame, report_day) -> list[dict]:
    """Past reported EPS vs estimate from Yahoo's earnings-dates table, oldest first, the most recent 16.

    Yahoo returns the table newest first, so it is sorted before trimming."""
    rows = []
    for ts, r in ed.sort_index().iterrows():
        if ts.normalize() >= report_day:
            continue
        est, act = r.get("EPS Estimate"), r.get("Reported EPS")
        if pd.isna(est) or pd.isna(act):
            continue
        rows.append({"date": str(ts.date()), "estimate": float(est), "actual": float(act),
                     "surprise_pct": float(r.get("Surprise(%)")) if not pd.isna(r.get("Surprise(%)")) else None})
    return rows[-16:]


def _pdf_curves(m: dict) -> dict:
    """Density of the top three models and the blend on a grid, for the model-fit chart."""
    if m.get("status") != "ok":
        return {}
    sims = m["sims"]
    lo, hi = np.percentile(sims, [0.5, 99.5])
    grid = np.linspace(lo, hi, 81)
    curves = {}
    for f, row in list(zip(m["fits"], m["table"]))[:3]:
        try:
            curves[f.name] = np.asarray(f.pdf(grid), dtype=float).tolist()
        except Exception:
            pass
    return {"grid": grid.tolist(), "curves": curves}

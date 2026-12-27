"""Before / after earnings screens.

1. Pre-earnings long straddle, after Gao, Xing and Zhang (2018, JFQA 53(6), "Anticipating Uncertainty: Straddles
   around Earnings Announcements"). From the abstract (the full text is paywalled): ATM straddles held from 3 days
   before the announcement to the announcement date earned 3.34% on average, more so for smaller firms, higher
   volatility, higher kurtosis, more volatile past earnings surprises and lower trading volume / higher costs.
   Our reading of the exit: the last close before the news is public (report-day close for after-close reports,
   the day before for before-open reports), so the trade never holds through the announcement or the IV crush.

2. HV minus IV with an earnings-timing tag, after Chung and Louis (2017, J. Empirical Finance 40, "Earnings
   announcements and option returns"). From the abstract: straddles bought just before announcements earned positive
   returns, straddles bought just after earned more negative returns than usual; a version buying pre-announcement
   names in the top HV-IV quintile and selling post-announcement names in the bottom quintile earned 14.9% at
   quoted prices. The full text was not available, so the windows (15 sessions, ending 3 before) and the 1-year HV
   follow the summary the user supplied and Goyal-Saretto's volatility spread. The JFQA paper above reports no
   link between straddle returns and HV-IV, so this is shown as a tag, not a signal.

Neither has historical option prices here, so rankings are a labeled heuristic ("paper heuristic, not fitted") and
the trades are never ranked with the main IV Crush / Big Move cards. A post-earnings short-vol idea is shown only as a
defined-risk structure (never a naked short straddle).
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd
from scipy.optimize import brentq

from core import paper
from core import trading_calendar as tc
from core.earnings import build_history, reconcile_report, report_session, summarize, usual_session
from core.event_vol import SQRT_2_OVER_PI, atm_snapshot, expiries_covering, isolate_event
from core.pricing import bs_price

PRE_FEATURES = {
    # key: (label, sign: +1 higher is better for the long straddle, -1 lower is better)
    "log_cap": ("Market cap (log $)", -1),
    "hv252": ("Volatility, 1 year (%)", 1),
    "kurt": ("Return kurtosis, 1 year (excess)", 1),
    "surprise_sd": ("Past EPS surprise volatility (pts)", 1),
    "log_dvol": ("Dollar volume, 20 sessions (log $)", -1),
    "imp_hist": ("Implied ÷ past earnings move", -1),
}
GXZ = "Gao, Xing & Zhang (2018, JFQA)"
CL = "Chung & Louis (2017, J. Empirical Finance)"


# ---------------------------------------------------------------- dates
def gxz_dates(report_date, session: str | None, entry_days: int = 3) -> dict:
    """Entry close (entry_days sessions before the report date) and exit close (last close before the news)."""
    rep = tc.session_on_or_after(pd.Timestamp(report_date))
    entry = rep
    for _ in range(entry_days):
        entry = tc.previous_session(entry)
    exit_ = rep if session == tc.AFTER_CLOSE else tc.previous_session(rep)
    return {"entry": entry, "exit": exit_}


def sessions_between(a, b) -> int:
    """Sessions after a up to and including b (negative if b is before a)."""
    a, b = pd.Timestamp(a).normalize(), pd.Timestamp(b).normalize()
    if a == b:
        return 0
    sign = 1 if b > a else -1
    lo, hi = (a, b) if sign > 0 else (b, a)
    n, d = 0, lo
    while d < hi:
        d = tc.next_session(d)
        n += 1
    return sign * n


def entry_status(as_of, entry, exit_) -> tuple[str, int]:
    """("today" | "opens" | "late" | "passed", sessions until entry)."""
    n = sessions_between(as_of, entry)
    if n == 0:
        return "today", 0
    if n > 0:
        return "opens", n
    return ("late", n) if pd.Timestamp(as_of).normalize() < pd.Timestamp(exit_).normalize() else ("passed", n)


# ---------------------------------------------------------------- characteristics
def hv_1y(prices: pd.DataFrame, as_of=None) -> float:
    c = prices["Close"] if as_of is None else prices["Close"][prices.index <= pd.Timestamp(as_of)]
    r = np.log(c / c.shift(1)).dropna().iloc[-252:]
    return float(r.std(ddof=1) * math.sqrt(252)) if len(r) >= 120 else float("nan")


def kurtosis_1y(prices: pd.DataFrame, as_of=None) -> float:
    c = prices["Close"] if as_of is None else prices["Close"][prices.index <= pd.Timestamp(as_of)]
    r = np.log(c / c.shift(1)).dropna().iloc[-252:]
    return float(pd.Series(r).kurt()) if len(r) >= 120 else float("nan")


def dollar_volume_20(prices: pd.DataFrame, as_of=None) -> float:
    p = prices if as_of is None else prices[prices.index <= pd.Timestamp(as_of)]
    if "Volume" not in p or len(p) < 10:
        return float("nan")
    return float((p["Close"] * p["Volume"]).iloc[-20:].mean())


def surprise_sd(eps: pd.DataFrame | None, before, n: int = 12) -> float:
    """Std of the last n EPS surprises (%), reports before `before`. Needs 4."""
    if eps is None or not len(eps) or "Surprise(%)" not in eps:
        return float("nan")
    s = eps.sort_index()
    s = pd.to_numeric(s.loc[[t.normalize() < pd.Timestamp(before) for t in s.index], "Surprise(%)"], errors="coerce").dropna()
    s = s.iloc[-n:]
    return float(s.std(ddof=1)) if len(s) >= 4 else float("nan")


def _log(x) -> float:
    return math.log(x) if x and x == x and x > 0 else float("nan")


# ---------------------------------------------------------------- carry and break-even
def straddle_model(S: float, K: float, T: float, r: float, base_vol: float, event_var: float, q: float = 0.0) -> float:
    """Straddle value with ordinary vol plus a one-off event variance still to come: σ²T = base²T + event_var."""
    if T <= 0:
        return max(S - K, 0) + max(K - S, 0)
    sig = math.sqrt(base_vol ** 2 + event_var / T)
    return float(bs_price(S, K, T, r, sig, "C", q) + bs_price(S, K, T, r, sig, "P", q))


def carry(spot: float, strike: float, T_entry: float, T_exit: float, r: float, base_vol: float, event_var: float,
          spread: float, fill_share: float = 0.5, commission: float = 0.65, q: float = 0.0) -> dict:
    """$ per straddle (x100) if the stock and the priced-in event are unchanged at the exit close, and how big the
    priced-in move must get by then to break even after the spread both ways and 4 commissions.

    spread: straddle ask - bid in $ per share (assumed the same at exit)."""
    out = {"carry": float("nan"), "need_move_pct": float("nan"), "now_move_pct": float("nan"),
           "entry_cost": float("nan"), "theta_part": float("nan")}
    if not all(x == x and x is not None for x in (spot, strike, base_vol, event_var, spread)) or T_exit <= 0:
        return out
    half = fill_share * spread / 2
    comm = commission * 4
    v_in = straddle_model(spot, strike, T_entry, r, base_vol, event_var, q)
    v_out = straddle_model(spot, strike, T_exit, r, base_vol, event_var, q)
    pay = (v_in + half) * 100
    get = (v_out - half) * 100
    out.update(entry_cost=pay, carry=get - pay - comm, theta_part=(v_out - v_in) * 100,
               now_move_pct=math.sqrt(event_var) * SQRT_2_OVER_PI * 100)
    target = pay + comm
    f = lambda ev: (straddle_model(spot, strike, T_exit, r, base_vol, ev, q) - half) * 100 - target
    hi = max(event_var * 4, 0.01)
    try:
        if f(0) >= 0:
            out["need_move_pct"] = 0.0
        else:
            while f(hi) < 0 and hi < 4:
                hi *= 2
            ev_need = brentq(f, 0, hi, xtol=1e-10)
            out["need_move_pct"] = math.sqrt(ev_need) * SQRT_2_OVER_PI * 100
    except (ValueError, RuntimeError):
        pass
    return out


# ---------------------------------------------------------------- one name, light pass
def light_inputs(row: dict, provider, s, as_of, mode: str) -> dict:
    """Quotes and history for one name, without the model fits. mode: "pre" (upcoming) or "post" (just reported)."""
    from providers.base import DataError
    tkr = row["ticker"]
    rep_day = pd.Timestamp(row["report_date"]).normalize()
    out = {"ticker": tkr, "company": row.get("company", ""), "report_date": str(rep_day.date()), "mode": mode,
           "market_cap": row.get("market_cap"), "problems": []}
    r, q = s.risk_free, 0.0
    try:
        ed = provider.earnings_dates(tkr, limit=s.lookback_years * 4 + 8) if mode == "pre" else None
        years = s.lookback_years if mode == "pre" else 2
        start = as_of - pd.DateOffset(years=years) - pd.Timedelta(days=30)
        prices = provider.history(tkr, start, as_of + pd.Timedelta(days=1))
        spot = float(provider.spot(tkr))
        exps = provider.expirations(tkr)
    except DataError as e:
        out["error"] = str(e)
        return out
    out.update(spot=spot, hv252=hv_1y(prices, as_of), dvol=dollar_volume_20(prices, as_of))
    chains = {}

    def chain(e):
        if e not in chains:
            chains[e] = provider.chain(tkr, e)
        return chains[e]

    # 30-day ATM IV (both screens)
    dated = [(e, tc.year_fraction(as_of, e)) for e in sorted(exps) if tc.year_fraction(as_of, e) > 0]
    pts = []
    for e, T in [x for x in dated if x[1] <= 30 / 365][-1:] + [x for x in dated if x[1] > 30 / 365][:1]:
        try:
            snap = atm_snapshot(*chain(e), spot, T, r, q)
        except DataError:
            continue
        if snap and snap["iv_source"] == "two-sided quotes":
            pts.append((T, snap["iv"]))
    out["iv30"] = paper.iv30(pts)
    out["hv_iv"] = (out["hv252"] - out["iv30"]) * 100 if out["iv30"] == out["iv30"] else float("nan")
    if mode == "post":
        return out

    # ---- pre-earnings straddle inputs
    report_times = list(ed.index)
    past = [t for t in report_times if t.normalize() < rep_day]
    usual = usual_session(report_session(t) for t in past)
    rep = reconcile_report(rep_day, row.get("when", "unknown"), None, usual)
    session = rep.get("assumed_session")
    d = gxz_dates(rep_day, session, s.pre_entry_days)
    status, n_to_entry = entry_status(as_of, d["entry"], d["exit"])
    hist = build_history(report_times, prices, rep_day, s.lookback_years, s.sameq_window_days, as_of=as_of)
    summ = summarize(hist, s.big_move_pct)
    out.update(session=session, entry_date=str(d["entry"].date()), exit_date=str(d["exit"].date()), status=status,
               sessions_to_entry=n_to_entry, kurt=kurtosis_1y(prices, as_of),
               surprise_sd=surprise_sd(ed, rep_day), n_moves=summ["n_moves"],
               past_avg_move=summ.get("all_avg_abs", float("nan")))
    covering = expiries_covering(exps, rep["reaction_date"])
    e1 = snap1 = None
    for e in covering[:3]:
        T = tc.year_fraction(as_of, e)
        try:
            snap = atm_snapshot(*chain(e), spot, T, r, q)
        except DataError:
            continue
        if snap is not None:
            e1, T1, snap1 = e, T, snap
            break
    if snap1 is None:
        out["error"] = "no usable chain covering the report"
        return out
    snap2 = T2 = None
    for e in [x for x in covering if x > e1][:3]:
        try:
            sn = atm_snapshot(*chain(e), spot, tc.year_fraction(as_of, e), r, q)
        except DataError:
            continue
        if sn and not math.isnan(sn["iv"]):
            snap2, T2 = sn, tc.year_fraction(as_of, e)
            break
    from core.earnings import realized_vol
    rv = realized_vol(prices, pd.to_datetime(hist["reaction_date"]) if len(hist) else [], s.rv_window, as_of=as_of)
    ev = isolate_event(snap1["iv"], T1, snap2["iv"] if snap2 else None, T2, rv=rv, straddle=snap1["straddle"], spot=spot)
    strad = paper.straddle_quote(*chain(e1), snap1["strike"])
    out.update(expiry=e1, strike=snap1["strike"], atm_iv=snap1["iv"], straddle=strad, event_method=ev["method"],
               implied_pct=ev["implied_abs_move"] * 100 if ev["method"] else float("nan"),
               base_vol=ev["base_vol"] if ev["base_vol"] == ev["base_vol"] else rv)
    out["imp_hist"] = (out["implied_pct"] / out["past_avg_move"]
                       if out["past_avg_move"] and out["past_avg_move"] == out["past_avg_move"] else float("nan"))
    # carry from the entry close (or now, if the window is open or late) to the exit close
    start = pd.Timestamp(as_of) if status in ("today", "late") else d["entry"]
    if ev["method"] and not strad["stale"] and status != "passed":
        out["carry"] = carry(spot, snap1["strike"], tc.year_fraction(start, e1), tc.year_fraction(d["exit"], e1), r,
                             out["base_vol"], ev["event_var"], strad["ask"] - strad["bid"], s.fill_share, s.commission)
    return out


def pre_features(x: dict) -> dict:
    return {"log_cap": _log(x.get("market_cap")), "hv252": (x.get("hv252") or float("nan")) * 100,
            "kurt": x.get("kurt", float("nan")), "surprise_sd": x.get("surprise_sd", float("nan")),
            "log_dvol": _log(x.get("dvol")), "imp_hist": x.get("imp_hist", float("nan"))}


# ---------------------------------------------------------------- gates and scoring
def pre_gates(rows: list[dict], s) -> tuple[list[dict], list[dict]]:
    """GXZ gates in order; returns (eligible rows, funnel [{gate, removed, left}])."""
    gates = [
        ("data fetched", lambda x: not x.get("error")),
        (f"price ≥ ${s.min_price:g}", lambda x: (x.get("spot") or 0) >= s.min_price),
        ("entry not passed", lambda x: x.get("status") in ("today", "opens", "late")),
        ("two-sided straddle quote", lambda x: not (x.get("straddle") or {}).get("stale", True)),
        (f"spread ≤ {s.pre_max_spread_pct:g}% of premium",
         lambda x: ((x.get("straddle") or {}).get("spread_pct") or 1e9) <= s.pre_max_spread_pct),
        (f"≥ {s.pre_min_features} of 6 characteristics",
         lambda x: sum(v == v for v in pre_features(x).values()) >= s.pre_min_features),
    ]
    left, funnel = list(rows), [{"gate": "upcoming reports pulled", "removed": 0, "left": len(rows)}]
    for name, ok in gates:
        keep = [x for x in left if ok(x)]
        funnel.append({"gate": name, "removed": len(left) - len(keep), "left": len(keep)})
        left = keep
    return left, funnel


def score_pre(rows: list[dict]) -> dict:
    """Equal-weight percentile score in GXZ's directions; Q1 = most favorable. Mutates rows."""
    if not rows:
        return {"pool": 0, "reliable": False}
    df = pd.DataFrame([pre_features(x) for x in rows])
    sc = paper.heuristic_scores(df, {k: 1.0 for k in PRE_FEATURES}, {k: v[1] for k, v in PRE_FEATURES.items()})
    q, n, reliable = paper.quintiles(sc["score"])
    for x, (_, r), quint in zip(rows, sc.iterrows(), q):
        x.update(score=float(r["score"]), n_features=int(r["n_features"]), quintile=quint, features=pre_features(x))
    return {"pool": n, "reliable": reliable}


def tag_hv_iv(pre: list[dict], post: list[dict], as_of) -> dict:
    """Chung-Louis tag: BEFORE (3..window sessions to the report) or AFTER (within window sessions since), HV-IV
    quintile over the combined pool. Flags: BEFORE + Q1 (HV far above IV: cheap vol); AFTER + Q5 (IV far above HV)."""
    rows = [x for x in pre + post if x.get("hv_iv") == x.get("hv_iv") and x.get("hv_iv") is not None]
    for x in pre:
        x["timing"], x["sessions"] = "BEFORE", sessions_between(as_of, x["report_date"])
    for x in post:
        x["timing"], x["sessions"] = "AFTER", -sessions_between(x["report_date"], as_of)
    if not rows:
        return {"pool": 0, "reliable": False}
    q, n, reliable = paper.quintiles(pd.Series([x["hv_iv"] for x in rows]))
    for x, quint in zip(rows, q):
        x["hv_iv_q"] = quint
        x["flag"] = ("cheap pre-earnings vol" if x["timing"] == "BEFORE" and quint == "Q1"
                     else "rich post-earnings vol" if x["timing"] == "AFTER" and quint == "Q5" else "")
    return {"pool": n, "reliable": reliable}


# ---------------------------------------------------------------- forward-test log (real quotes, not a backtest)
PRE_LOG_COLS = ["ticker", "report_date", "session", "expiry", "strike", "entry_date", "exit_date", "entry_at",
                "entry_bid", "entry_ask", "entry_mid", "exit_at", "exit_bid", "exit_ask", "exit_mid", "ret_mid",
                "ret_fill", "score", "quintile"]


def log_pre_entries(log: pd.DataFrame, rows: list[dict], now, fill_share: float = 0.5) -> tuple[pd.DataFrame, int]:
    """Late-session live scans on the entry day: record the straddle quote for every eligible name."""
    today = str(pd.Timestamp(now).tz_convert(tc.ET).date())
    have = set(zip(log["ticker"], log["report_date"])) if len(log) else set()
    new = []
    for x in rows:
        st = x.get("straddle") or {}
        if x.get("entry_date") != today or st.get("stale", True) or (x["ticker"], x["report_date"]) in have:
            continue
        new.append({"ticker": x["ticker"], "report_date": x["report_date"], "session": x.get("session"),
                    "expiry": x["expiry"], "strike": x["strike"], "entry_date": x["entry_date"],
                    "exit_date": x["exit_date"], "entry_at": pd.Timestamp(now).isoformat(), "entry_bid": st["bid"],
                    "entry_ask": st["ask"], "entry_mid": st["mid"], "score": x.get("score"), "quintile": x.get("quintile")})
    if not new:
        return log, 0
    return pd.concat([log, pd.DataFrame(new)], ignore_index=True).reindex(columns=PRE_LOG_COLS), len(new)


def log_pre_exits(log: pd.DataFrame, provider, now, fill_share: float = 0.5) -> tuple[pd.DataFrame, list[str]]:
    """Late-session live scans on the exit day: quote the same strike and expiry and record the return."""
    from providers.base import DataError
    today = str(pd.Timestamp(now).tz_convert(tc.ET).date())
    notes = []
    if not len(log):
        return log, notes
    log = log.copy()
    for i, x in log.iterrows():
        if x["exit_date"] != today or pd.notna(x.get("exit_mid")):
            continue
        try:
            c, p = provider.chain(x["ticker"], x["expiry"])
        except DataError as e:
            notes.append(f"{x['ticker']}: exit quote failed ({e})")
            continue
        st = paper.straddle_quote(c, p, float(x["strike"]))
        if st["stale"]:
            notes.append(f"{x['ticker']}: exit straddle has no two-sided quote; left open")
            continue
        half_in = fill_share * (x["entry_ask"] - x["entry_bid"]) / 2
        half_out = fill_share * (st["ask"] - st["bid"]) / 2
        log.loc[i, ["exit_at", "exit_bid", "exit_ask", "exit_mid"]] = [pd.Timestamp(now).isoformat(), st["bid"],
                                                                       st["ask"], st["mid"]]
        log.loc[i, "ret_mid"] = st["mid"] / x["entry_mid"] - 1
        log.loc[i, "ret_fill"] = (st["mid"] - half_out) / (x["entry_mid"] + half_in) - 1
        notes.append(f"{x['ticker']}: straddle {log.loc[i, 'ret_fill'] * 100:+.1f}% at the assumed fill")
    return log, notes


def load_log(path) -> pd.DataFrame:
    try:
        return pd.read_csv(path, dtype={"ticker": str, "report_date": str, "entry_date": str, "exit_date": str,
                                        "expiry": str})
    except (FileNotFoundError, pd.errors.EmptyDataError):
        return pd.DataFrame(columns=PRE_LOG_COLS)

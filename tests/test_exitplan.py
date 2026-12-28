"""Exit plans: flat-stock actions by structure, bounce-hold refusals, and real dates and times."""
import numpy as np
import pandas as pd
import pytest

from config import Config
from core import chart, exitplan
from core import trading_calendar as tc
from core.evaluate import evaluate, reaction_curve
from core.event_vol import isolate_event
from core.structures import CALL_SPREAD, CONDOR, PUT_SPREAD, STRADDLE, STRANGLE, build_structures
from tests.conftest import synthetic_chain
from tests.helpers import bars, range_bound, uptrend

CFG = Config()
SPOT, R, T1, T2 = 54.27, 0.04, 24 / 365, 52 / 365
EV = isolate_event(0.6825, T1, 0.542, T2)
REACT, EXPIRY = pd.Timestamp("2027-01-14"), pd.Timestamp("2027-02-05")


def position(name, chart_series=None, reaction=REACT, expiry=EXPIRY):
    calls, puts = synthetic_chain()
    sts, _ = build_structures(calls, puts, SPOT, EV["implied_abs_move"], T1, R, CFG, [name])
    st = sts[0]
    sims = np.random.default_rng(1).normal(0, 12, 20000)
    tl = T1 - 1 / 365
    ev = evaluate(st, SPOT, sims, T1, tl, EV["event_var"], R, CFG, past_moves_pct=[5, -7, 9, -3, 12, -10, 4, -6])
    ch = chart.analyze(chart_series if chart_series is not None else uptrend(a=30, b=SPOT), CFG)
    cc = chart.check(name, SPOT, ev["breakevens"], st.legs, ch, CFG)
    curve = reaction_curve(st, SPOT, T1, tl, EV["event_var"], R, CFG)
    ctx = {"spot": SPOT, "implied_move": EV["implied_abs_move"], "reaction_date": reaction, "expiry": expiry,
           "T1": T1, "time_left": tl, "event_var": EV["event_var"], "r": R, "q": 0.0, "curve": curve,
           "chart_check": cc}
    return exitplan.build(st, ev, ch, ctx, CFG), st, ev


def test_flat_stock_straddle_gets_out_condor_takes_profit():
    s_plan, _, _ = position(STRADDLE)
    c_plan, _, _ = position(CONDOR, range_bound(mid=SPOT, amp=SPOT * 0.15))
    assert s_plan["no_movement"]["action"] == "get out"
    assert c_plan["no_movement"]["action"] == "take profit"
    s_line = dict(s_plan["lines"])["No movement"]
    c_line = dict(c_plan["lines"])["No movement"]
    assert s_line.endswith("get out.") and "this is the win" in c_line


@pytest.mark.parametrize("name", [CONDOR, STRADDLE, STRANGLE, CALL_SPREAD, PUT_SPREAD])
def test_every_plan_has_target_check_and_dated_final_exit(name):
    plan, st, ev = position(name)
    lines = dict(plan["lines"])
    tp = plan["take_profit"]
    assert tp["limit"] > 0 and "$" in lines["Take profit"] and ("Sell at" in tp["text"] or "Buy back at" in tp["text"])
    assert "Needs the stock" in tp["text"]
    assert plan["no_movement"]["at"] == pd.Timestamp("2027-01-14 11:00", tz=tc.ET)
    assert "Thu Jan 14 3:45 PM" in lines["Final exit"]
    assert exitplan.GAP_NOTE in plan["notes"]


def test_take_profit_cap_and_limit_price():
    plan, st, ev = position(CALL_SPREAD)
    tp = plan["take_profit"]
    assert tp["pnl"] <= 0.6 * ev["max_profit"] + 1e-9
    assert tp["pnl"] <= 0.8 * ev["best_pnl_5_95"] + 1e-9
    # the limit price recovers the target after paying the fill and every commission
    assert (tp["limit"] * 100 - ev["net_fill"] - ev["commissions"]) == pytest.approx(tp["pnl"], abs=0.01)


# ---------------------------------------------------------------- bounce holds
def fake_chart(levels, atr=1.0, trend="up"):
    return {"status": "ok", "atr": atr, "trend": trend, "close": 100.0, "sma": {50: 95.0}, "sma50_then": 94.0,
            "levels": [{"price": p, "kind": k, "label": k, "hard": h, "why": ""} for p, k, h in levels]}


SCHED = exitplan.schedule(REACT, EXPIRY, CFG)
BAND = (-15.0, 15.0)


def linear_value(S, tl):           # a call spread's value rising with the stock (test-only)
    return float(np.clip((S - 90) * 20, 0, 400))


def test_bounce_refused_when_level_not_hard():
    ch = fake_chart([(95.0, "swing", False), (104.0, "swing", False)])
    h = exitplan.bounce_hold(1, 100.0, ch, linear_value, SCHED, BAND, CFG, 20 / 365)
    assert not h["allowed"] and "not hard" in h["reason"]


def test_bounce_refused_when_gain_under_1_5x_loss():
    ch = fake_chart([(95.0, "sma200", True), (96.0, "swing", False)], atr=4.0)   # target barely above the level
    h = exitplan.bounce_hold(1, 100.0, ch, linear_value, SCHED, BAND, CFG, 20 / 365)
    assert not h["allowed"] and "not worth it" in h["reason"]


def test_bounce_refused_when_expiration_too_close():
    ch = fake_chart([(95.0, "sma200", True), (104.0, "swing", False)])
    close_exp = exitplan.schedule(REACT, pd.Timestamp("2027-01-15"), CFG)      # next session is expiration day
    h = exitplan.bounce_hold(1, 100.0, ch, linear_value, close_exp, BAND, CFG, 1 / 365)
    assert not h["allowed"] and "expiration" in h["reason"]


def test_bounce_allowed_and_named():
    ch = fake_chart([(95.0, "sma200", True), (104.0, "swing", False)])
    h = exitplan.bounce_hold(1, 100.0, ch, linear_value, SCHED, BAND, CFG, 20 / 365)
    assert h["allowed"] and h["level"]["price"] == 95.0 and h["target"]["price"] == 104.0
    assert h["stop"] == pytest.approx(95.0 - 0.25) and h["gain"] >= 1.5 * h["loss"]
    # put spread mirror: resistance above
    ch2 = fake_chart([(105.0, "sma200", True), (96.0, "swing", False)])
    put_value = lambda S, tl: float(np.clip((110 - S) * 20, 0, 400))
    assert exitplan.bounce_hold(-1, 100.0, ch2, put_value, SCHED, BAND, CFG, 20 / 365)["allowed"]


def test_bounce_refused_outside_modeled_moves():
    ch = fake_chart([(70.0, "sma200", True), (80.0, "swing", False)])
    h = exitplan.bounce_hold(1, 100.0, ch, linear_value, SCHED, BAND, CFG, 20 / 365)
    assert not h["allowed"] and "percentile" in h["reason"]


def test_hold_line_and_note_when_allowed():
    up = uptrend(a=30, b=SPOT)
    plan, _, _ = position(CALL_SPREAD, up)
    lines = dict(plan["lines"])
    if plan["hold"]["allowed"]:
        assert "Hold only if" in lines and exitplan.HOLD_NOTE in plan["notes"]
        assert "If holding for the bounce" in lines["Final exit"]
    else:
        assert "Don't hold this one" in lines["Moved against"] and exitplan.HOLD_NOTE not in plan["notes"]


# ---------------------------------------------------------------- times
def _assert_valid_times(sched, times, expiry):
    exp_close = tc.session_close(tc.session_on_or_before(expiry))
    for t in times:
        assert tc.is_session(t), t
        assert t <= tc.session_close(t), t
        assert t <= exp_close, t


def test_half_day_moves_times_earlier():
    s = exitplan.schedule(pd.Timestamp("2026-11-27"), pd.Timestamp("2026-12-11"), CFG)   # day after Thanksgiving
    assert s["final"] == pd.Timestamp("2026-11-27 12:45", tz=tc.ET)
    assert s["check"] == pd.Timestamp("2026-11-27 11:00", tz=tc.ET)
    assert s["place"] <= s["check"] < s["final"]


def test_no_time_on_holiday_or_after_expiration():
    # reaction Wed Nov 25: the hold session skips Thanksgiving and lands on the half day
    s = exitplan.schedule(pd.Timestamp("2026-11-25"), pd.Timestamp("2026-12-04"), CFG)
    assert s["next_session"] == pd.Timestamp("2026-11-27")
    assert s["hold_final"] == pd.Timestamp("2026-11-27 12:45", tz=tc.ET)
    _assert_valid_times(s, [s["place"], s["check"], s["final"], s["hold_final"]], pd.Timestamp("2026-12-04"))
    # reaction on expiration day: no hold, everything that day
    s2 = exitplan.schedule(pd.Timestamp("2027-01-15"), pd.Timestamp("2027-01-15"), CFG)
    assert not s2["hold_possible"] and s2["hold_final"] is None
    _assert_valid_times(s2, [s2["place"], s2["check"], s2["final"]], pd.Timestamp("2027-01-15"))


@pytest.mark.parametrize("name", [CONDOR, STRADDLE, CALL_SPREAD, PUT_SPREAD])
def test_plan_times_valid(name):
    plan, _, _ = position(name)
    _assert_valid_times(plan["schedule"], plan["times"], EXPIRY)

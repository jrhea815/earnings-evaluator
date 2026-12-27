"""Before / after earnings screens: dates, carry and break-even, light pass, gates, HV-IV tag, forward-test log."""
import math

import pandas as pd
import pytest

from core import timing
from core import trading_calendar as tc
from core.settings import Settings
from tests.mock_provider import AS_OF, MockData

ET = tc.ET


def test_gxz_dates_sessions_and_holidays():
    amc = timing.gxz_dates("2026-11-12", tc.AFTER_CLOSE)
    assert str(amc["entry"].date()) == "2026-11-09" and str(amc["exit"].date()) == "2026-11-12"
    bmo = timing.gxz_dates("2026-11-12", tc.BEFORE_OPEN)
    assert str(bmo["exit"].date()) == "2026-11-11"
    mlk = timing.gxz_dates("2027-01-20", tc.AFTER_CLOSE)          # Mon Jan 18 2027 is a holiday
    assert str(mlk["entry"].date()) == "2027-01-14"


def test_entry_status():
    e, x = pd.Timestamp("2026-11-09"), pd.Timestamp("2026-11-12")
    assert timing.entry_status(pd.Timestamp("2026-11-09"), e, x) == ("today", 0)
    assert timing.entry_status(pd.Timestamp("2026-11-05"), e, x) == ("opens", 2)
    assert timing.entry_status(pd.Timestamp("2026-11-10"), e, x)[0] == "late"
    assert timing.entry_status(pd.Timestamp("2026-11-13"), e, x)[0] == "passed"


def test_carry_no_time_no_cost_is_flat():
    c = timing.carry(100, 100, 0.05, 0.05, 0.04, 0.3, 0.004, spread=0.0, commission=0.0)
    assert c["carry"] == pytest.approx(0, abs=1e-6)
    assert c["need_move_pct"] == pytest.approx(c["now_move_pct"], rel=1e-4)


def test_carry_decay_and_costs_need_a_bigger_move():
    c = timing.carry(100, 100, 0.06, 0.05, 0.04, 0.3, 0.004, spread=0.4)
    assert c["carry"] < 0 and c["theta_part"] < 0
    assert c["need_move_pct"] > c["now_move_pct"]
    # meeting the break-even move exactly recovers costs
    ev = (c["need_move_pct"] / 100 / math.sqrt(2 / math.pi)) ** 2
    back = timing.carry(100, 100, 0.05, 0.05, 0.04, 0.3, ev, spread=0.4)
    assert back["now_move_pct"] == pytest.approx(c["need_move_pct"], rel=1e-6)


def test_characteristics():
    m = MockData()
    px = m.history("X", "2025-01-01", "2026-11-11")
    assert 0.2 < timing.hv_1y(px) < 0.5
    assert timing.kurtosis_1y(px) > -1
    assert timing.dollar_volume_20(px) > 0
    ed = pd.DataFrame({"Surprise(%)": [1.0, 5.0, -3.0, 8.0, 2.0]},
                      index=pd.DatetimeIndex(pd.date_range("2025-01-01", periods=5, freq="90D")))
    assert timing.surprise_sd(ed, "2027-01-01") == pytest.approx(pd.Series([1, 5, -3, 8, 2.0]).std())
    assert math.isnan(timing.surprise_sd(ed.iloc[:3], "2027-01-01"))


def _pre(provider=None, as_of=AS_OF):
    row = {"ticker": "MOCK", "report_date": "2026-11-12", "when": "after close", "market_cap": 5e9}
    return timing.light_inputs(row, provider or MockData(), Settings(), as_of, "pre")


def test_light_pass_pre_on_mock():
    x = _pre()
    assert not x.get("error"), x.get("error")
    assert x["session"] == tc.AFTER_CLOSE and x["entry_date"] == "2026-11-09" and x["exit_date"] == "2026-11-12"
    assert x["status"] == "late" and x["expiry"] == "2026-11-13" and x["strike"] == 100.0
    assert x["event_method"] == "term structure" and x["implied_pct"] > 3
    assert x["carry"]["need_move_pct"] > x["carry"]["now_move_pct"]
    assert x["n_moves"] >= 8 and x["imp_hist"] > 0


def test_light_pass_post_and_failure():
    row = {"ticker": "MOCK", "report_date": "2026-11-05", "market_cap": 5e9}
    y = timing.light_inputs(row, MockData(), Settings(), AS_OF, "post")
    assert y["iv30"] > 0 and y["hv_iv"] == y["hv_iv"] and "carry" not in y
    z = timing.light_inputs(row, MockData(fail={"history"}), Settings(), AS_OF, "post")
    assert "mock history failed" in z["error"]


def _rows(n):
    out = []
    for i in range(n):
        out.append({"ticker": f"T{i}", "spot": 50.0, "status": "opens", "market_cap": 1e9 * (i + 1),
                    "straddle": {"stale": False, "spread_pct": 4.0 + i % 3, "mid": 3, "bid": 2.9, "ask": 3.1},
                    "hv252": 0.2 + i / 100, "kurt": 1 + i / 10, "surprise_sd": 2 + i, "dvol": 1e7 * (n - i),
                    "imp_hist": 1.0})
    return out


def test_pre_gates_count_each_removal_and_score():
    rows = _rows(30)
    rows[0]["error"] = "x"
    rows[1]["status"] = "passed"
    rows[2]["straddle"] = {"stale": True}
    rows[3]["straddle"] = dict(rows[3]["straddle"], spread_pct=25.0)
    ok, funnel = timing.pre_gates(rows, Settings())
    assert [f["removed"] for f in funnel] == [0, 1, 0, 1, 1, 1, 0]
    assert len(ok) == 26
    meta = timing.score_pre(ok)
    assert meta["pool"] == 26 and meta["reliable"]
    best = max(ok, key=lambda x: x["score"])
    # four of the six traits (vol, kurtosis, surprise sd, low dollar volume) favor the last rows; size favors the first
    assert best["quintile"] == "Q1" and best["ticker"] == "T29"
    one = timing.score_pre([dict(r, market_cap=1e9) for r in ok][:2])
    assert one["pool"] == 2 and not one["reliable"]


def test_hv_iv_flags_only_the_right_side():
    pre = [{"ticker": f"P{i}", "report_date": "2026-11-30", "hv_iv": float(i)} for i in range(10)]
    post = [{"ticker": f"A{i}", "report_date": "2026-11-02", "hv_iv": float(-i)} for i in range(10)]
    timing.tag_hv_iv(pre, post, AS_OF)
    assert {x["flag"] for x in pre if x["hv_iv_q"] == "Q1"} == {"cheap pre-earnings vol"}
    assert {x["flag"] for x in post if x["hv_iv_q"] == "Q5"} == {"rich post-earnings vol"}
    assert all(x["flag"] == "" for x in pre if x["hv_iv_q"] == "Q5")
    assert pre[0]["timing"] == "BEFORE" and pre[0]["sessions"] > 0 and post[0]["sessions"] < 0


def test_forward_log_entry_then_exit():
    x = _pre()
    x.update(entry_date="2026-11-09", score=0.8, quintile="Q1")
    lg, n = timing.log_pre_entries(timing.load_log("nope.csv"), [x], pd.Timestamp("2026-11-09 15:00", tz=ET))
    assert n == 1
    lg2, n2 = timing.log_pre_entries(lg, [x], pd.Timestamp("2026-11-09 15:30", tz=ET))
    assert n2 == 0                                                   # never logged twice
    lg3, notes = timing.log_pre_exits(lg, MockData(spot=106.0), pd.Timestamp("2026-11-12 15:00", tz=ET))
    assert lg3["ret_mid"].iloc[0] > 0 and lg3["ret_fill"].iloc[0] < lg3["ret_mid"].iloc[0] and notes


def test_scanner_timing_pass(monkeypatch):
    from scanner import run
    monkeypatch.setattr(run, "build_calendar", lambda days, s, log: (
        [{"ticker": "MOCK", "report_date": str(days[0].date()), "when": "after close", "market_cap": 5e9}], {}, []))
    out = run.timing_pass(MockData(), Settings(), AS_OF, AS_OF, lambda m: None)
    assert len(out["pre"]) == 1 and len(out["post"]) == 1
    assert out["pre_meta"]["funnel"][0]["left"] == 1
    assert "pool" in out["hv_iv_meta"]

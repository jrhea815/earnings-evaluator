"""Paper screener features, heuristic, logs; direction model labels, leakage and walk-forward behavior."""
import math

import numpy as np
import pandas as pd
import pytest

from core import direction, logs, paper
from core import trading_calendar as tc
from core.settings import Settings
from core.trading_calendar import ET


# ---------------------------------------------------------------- paper features
def test_paper_expiry_window():
    exps = ["2027-01-15", "2027-01-22", "2027-02-19", "2027-03-19"]
    # report Jan 14: Jan 15 is 1 day out (too close), Jan 22 is 8 days -> front; next = Feb 19
    assert paper.paper_expiries(exps, "2027-01-14") == ("2027-01-22", "2027-02-19")
    assert paper.paper_expiries(["2027-01-15"], "2027-01-14") == (None, None)


def test_iv30_interpolates_total_variance():
    v = paper.iv30([(20 / 365, 0.60), (48 / 365, 0.40)])
    w = (30 - 20) / (48 - 20)
    expected = math.sqrt(((1 - w) * 0.36 * 20 / 365 + w * 0.16 * 48 / 365) / (30 / 365))
    assert v == pytest.approx(expected)
    assert paper.iv30([(10 / 365, 0.5)]) == 0.5


def test_features_values():
    front, nxt = {"iv": 0.6825}, {"iv": 0.542}
    strad = {"mid": 7.5, "stale": False, "bid": 7.3, "ask": 7.7, "spread_pct": 5.3}
    chain = (pd.DataFrame({"volume": [100], "openInterest": [400]}), pd.DataFrame({"volume": [50], "openInterest": [100]}))
    f = paper.features(front, nxt, strad, 54.27, 0.40, 18.0, [chain], float("nan"), float("nan"))
    assert f["kink"] == pytest.approx(0.6825 / 0.542 - 1)
    assert f["iv_hv"] == pytest.approx(0.6825 / 0.40)
    assert f["vol_surge"] == pytest.approx(150 / 500)
    assert f["implied_move"] == pytest.approx(7.5 / 54.27 * 100)
    assert f["rv20"] == pytest.approx(40.0) and f["vix"] == 18.0 and math.isnan(f["iv_chg5"])


def test_heuristic_prefers_bigger_kink_and_handles_missing():
    rows = pd.DataFrame({"ticker": list("ABCD"), "kink": [0.5, 0.1, 0.3, np.nan], "iv_hv": [1.5, 1.5, 1.5, 2.0],
                         "rv20": [30, 30, 30, 30]})
    out = paper.heuristic_scores(rows)
    s = dict(zip(out["ticker"], out["score"]))
    assert s["A"] > s["C"] > s["B"]
    assert out.loc[out["ticker"] == "D", "n_features"].iloc[0] == 2     # kink missing, still scored
    q, n, reliable = paper.quintiles(out["score"])
    assert n == 4 and not reliable and q.loc[out["score"].idxmax()] == "Q1"


def test_rv20_sign_is_reversed():
    rows = pd.DataFrame({"ticker": ["LOW", "HIGH"], "rv20": [20.0, 60.0]})
    out = paper.heuristic_scores(rows, weights={"rv20": 1.0})
    assert out.loc[0, "score"] > out.loc[1, "score"]


def test_costs_and_sizing():
    c = paper.cost_impact({"bid": 7.3, "ask": 7.7, "mid": 7.5, "stale": False})
    assert c["full"] == pytest.approx(40) and c["half"] == pytest.approx(20)
    assert paper.max_contracts(250, 100_000, 1.0) == 4
    assert paper.max_contracts(250, 0, 1.0) == 0


# ---------------------------------------------------------------- logs
def _result(report_date, strike=55.0, mid=7.5):
    return {"spot": 54.27, "report": {"report_date": report_date, "assumed_session": "after close"},
            "paper": {"eligible": True, "front": "2027-01-22", "strike": strike, "score": 0.7,
                      "straddle": {"bid": mid - 0.2, "ask": mid + 0.2, "mid": mid, "spread_pct": 5.3, "stale": False},
                      "features": {"kink": 0.26}}}


class ExitProvider:
    def chain(self, t, e):
        df = pd.DataFrame({"strike": [55.0], "bid": [2.0], "ask": [2.2], "lastPrice": [2.1], "volume": [1],
                           "openInterest": [1]})
        return df, df.copy()

    def spot(self, t):
        return 56.0


def test_entry_at_t_minus_1_and_exit_at_t_plus_1_with_holiday():
    # report Fri 2026-01-16 (MLK Monday 01-19 closed): t-1 = Thu 01-15, t+1 = Tue 01-20
    entry_now = pd.Timestamp("2026-01-15 15:00", tz=ET)
    df = logs.load_straddles("missing.csv")
    df, n = logs.log_entries(df, {"XYZ": _result("2026-01-16")}, entry_now)
    assert n == 1 and df.loc[0, "entry_date"] == "2026-01-15"
    df2, n2 = logs.log_entries(df, {"XYZ": _result("2026-01-16")}, pd.Timestamp("2026-01-14 15:00", tz=ET))
    assert n2 == 0                                             # not t-1 yet
    exit_now = pd.Timestamp("2026-01-20 15:00", tz=ET)
    out, notes = logs.log_exits(df, ExitProvider(), exit_now)
    assert out.loc[0, "exit_date"] == "2026-01-20"
    assert out.loc[0, "y_mid"] == pytest.approx((7.5 - 4.2) / 7.5)
    early, _ = logs.log_exits(df, ExitProvider(), pd.Timestamp("2026-01-16 15:00", tz=ET))
    assert pd.isna(early.loc[0, "exit_mid"])


def test_late_session_rule():
    assert logs.late_session(pd.Timestamp("2026-01-15 15:00", tz=ET))
    assert not logs.late_session(pd.Timestamp("2026-01-15 10:00", tz=ET))
    assert not logs.late_session(pd.Timestamp("2026-01-17 15:00", tz=ET))      # Saturday


def test_ivrv_gap_needs_four_reports():
    sl = pd.DataFrame({"ticker": ["A"] * 4, "report_date": ["2025-01-10", "2025-04-10", "2025-07-10", "2025-10-10"],
                       "entry_mid": [5.0] * 4, "entry_spot": [100.0] * 4, "exit_spot": [103.0, 97.0, 100.0, 106.0]})
    assert paper.ivrv_gap(sl, "A", "2026-01-10") == pytest.approx(5 - (3 + 3 + 0 + 6) / 4)
    assert math.isnan(paper.ivrv_gap(sl.iloc[:3], "A", "2026-01-10"))


# ---------------------------------------------------------------- direction model
def test_label_band():
    assert direction.label(4.0, 6.0) == "up"
    assert direction.label(-4.0, 6.0) == "down"
    assert direction.label(2.0, 6.0) == "flat"
    assert direction.label(2.0, float("nan")) is None


def test_features_use_no_future_data():
    days = tc.nyse().sessions_in_range("2024-01-02", "2024-12-31")
    rng = np.random.default_rng(0)
    px = pd.DataFrame({"Close": 100 * np.exp(np.cumsum(rng.normal(0, 0.01, len(days))))}, index=days)
    prior = pd.DataFrame({"move": [3.0, -5.0, 4.0, -2.0], "gap": [2.0, -4.0, 3.0, -1.0]})
    base = pd.Timestamp("2024-07-15")
    a = direction.event_features(px, prior, base, "after close", "2024-07-15", None, px["Close"], px["Close"])
    px2 = px.copy()
    px2.loc[px2.index > base, "Close"] *= 3                     # change only the future
    b = direction.event_features(px2, prior, base, "after close", "2024-07-15", None, px2["Close"], px2["Close"])
    assert a == b


def _synthetic(n=6000, signal=True, seed=1):
    rng = np.random.default_rng(seed)
    dates = pd.to_datetime(rng.choice(pd.date_range("2016-01-01", "2025-12-31"), n))
    X = {f: rng.normal(0, 1, n) for f in direction.FEATURES}
    z = 1.2 * X["runup20"] if signal else rng.normal(0, 1, n)
    y = np.where(z + rng.normal(0, 1, n) > 0.6, "up", np.where(z + rng.normal(0, 1, n) < -0.6, "down", "flat"))
    return pd.DataFrame({"date": dates, "y": y, **X})


def test_walk_forward_passes_only_with_real_signal():
    good = direction.walk_forward(_synthetic(signal=True), n_boot=200)
    noise = direction.walk_forward(_synthetic(signal=False), n_boot=200)
    assert good["passes"] and good["improvement"] > 0
    assert not noise["passes"]


def test_pipeline_paper_block_with_mock():
    from core.analyze import analyze_ticker
    from mock_provider import AS_OF, REPORT, MockData
    row = {"ticker": "MOCK", "report_date": REPORT.date(), "when": "after close", "market_cap": 5e9}
    res = analyze_ticker(row, MockData(), Settings(), as_of=AS_OF, now=pd.Timestamp("2026-11-10 11:00", tz=ET),
                         context={"vix": 17.0})
    p = res["paper"]
    assert p["front"] == "2026-11-20" and p["eligible"]               # 8 days after the Nov 12 report
    assert p["features"]["kink"] > 0 and p["features"]["vix"] == 17.0
    assert p["trade"]["structure"] == "Iron butterfly"
    assert res["direction"]["status"] == "no model"


def test_eps_rows_keep_most_recent_oldest_first():
    from core.analyze import _eps_rows
    idx = pd.DatetimeIndex(pd.date_range("2015-01-15", periods=24, freq="91D")[::-1])
    ed = pd.DataFrame({"EPS Estimate": 1.0, "Reported EPS": 1.1, "Surprise(%)": 10.0}, index=idx)
    rows = _eps_rows(ed, pd.Timestamp("2030-01-01"))
    assert len(rows) == 16
    assert rows[-1]["date"] == str(idx.max().date()) and rows[0]["date"] < rows[-1]["date"]

import math

import pytest

from core.event_vol import M_RV, M_STRADDLE, M_TERM, atm_snapshot, expiries_covering, isolate_event, sigma_after_crush
from core.pricing import bs_price, implied_vol, quote


def test_falls_back_to_realized_vol_without_second_expiry():
    out = isolate_event(0.6825, 24 / 365, rv=0.38)
    assert out["method"] == M_RV
    assert out["implied_abs_move"] == pytest.approx(math.sqrt((0.6825**2 - 0.38**2) * 24 / 365) * math.sqrt(2 / math.pi))


def test_falls_back_when_base_variance_not_positive():
    # inverted so hard that base_var < 0 -> realized vol
    out = isolate_event(0.40, 10 / 365, 0.10, 40 / 365, rv=0.25)
    assert out["method"] == M_RV


def test_falls_back_to_straddle_when_everything_else_fails():
    out = isolate_event(0.20, 10 / 365, 0.10, 40 / 365, rv=0.50, straddle=2.0, spot=50.0)
    assert out["method"] == M_STRADDLE
    assert out["implied_abs_move"] == pytest.approx(0.04)


def test_raw_straddle_move_always_reported():
    out = isolate_event(0.6825, 24 / 365, 0.542, 52 / 365, straddle=7.5, spot=54.27)
    assert out["method"] == M_TERM
    assert out["straddle_move"] == pytest.approx(7.5 / 54.27)


def test_sigma_after_crush_floor():
    assert sigma_after_crush(0.30, 0.05, 0.01) == pytest.approx(0.2)        # floored at sqrt(0.04)
    assert sigma_after_crush(0.80, 0.1, 0.02) == pytest.approx(math.sqrt((0.64 * 0.1 - 0.02) / 0.1))


def test_implied_vol_round_trip():
    p = float(bs_price(100, 105, 0.1, 0.04, 0.55, "C"))
    assert implied_vol(p, 100, 105, 0.1, 0.04, "C") == pytest.approx(0.55, abs=1e-5)
    assert math.isnan(implied_vol(0.0, 100, 105, 0.1, 0.04, "C"))
    assert math.isnan(implied_vol(200, 100, 105, 0.1, 0.04, "C"))     # above no-arbitrage bound


def test_quote_marks_stale():
    assert quote(1.0, 1.2, 1.1)["stale"] is False
    q = quote(0, 0, 1.15)
    assert q["stale"] is True and q["mid"] == 1.15 and math.isnan(q["spread_pct"])


def test_atm_snapshot_iv_from_mid(chain):
    calls, puts = chain
    snap = atm_snapshot(calls, puts, 54.27, 24 / 365, 0.04)
    assert snap["strike"] == 55.0
    assert snap["iv"] == pytest.approx(0.68, abs=0.02)      # rounding of bid/ask moves it slightly
    assert snap["stale"] is False


def test_expiries_covering():
    assert expiries_covering(["2026-01-16", "2026-01-09", "2026-01-23"], "2026-01-10") == ["2026-01-16", "2026-01-23"]


def test_straddle_not_inflated_by_far_strike():
    # nearest common strike is 30 with the stock at 34.69 (DRUG, Dec 2026): the straddle must come from the ATM IV
    from conftest import synthetic_chain
    calls, puts = synthetic_chain(spot=34.69, T=19 / 365, vol=0.95, strikes=[25.0, 30.0, 40.0])
    snap = atm_snapshot(calls, puts, 34.69, 19 / 365, 0.04)
    assert snap["strike"] == 30.0 and snap["strike_gap_pct"] > 5
    assert snap["straddle_at_strike"] / 34.69 > 0.17          # inflated by ~4.69 of intrinsic value
    raw_atm = float(bs_price(34.69, 34.69, 19 / 365, 0.04, 0.95, "C") + bs_price(34.69, 34.69, 19 / 365, 0.04, 0.95, "P"))
    assert snap["straddle"] == pytest.approx(raw_atm, rel=0.05)


def test_stale_leg_iv_not_averaged_in():
    # IBN, Dec 2026: put had no bid/ask and an old $11 last trade -> 337% IV. Only the fresh call counts.
    import pandas as pd
    calls = pd.DataFrame({"strike": [37.0], "bid": [0.75], "ask": [0.90], "lastPrice": [0.72], "volume": [10], "openInterest": [100]})
    puts = pd.DataFrame({"strike": [37.0], "bid": [0.0], "ask": [0.0], "lastPrice": [11.0], "volume": [0], "openInterest": [70]})
    snap = atm_snapshot(calls, puts, 37.1, 19 / 365, 0.04)
    assert snap["iv"] == pytest.approx(snap["call_iv"]) and snap["iv"] < 0.4
    assert snap["iv_source"] == "two-sided quotes" and snap["stale"] is True

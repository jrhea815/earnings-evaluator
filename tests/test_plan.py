"""Technicals and action plan levels."""
import numpy as np
import pandas as pd
import pytest

from core import technicals as tq
from core.plan import action_plan, price_levels
from core.settings import Settings
from core.trading_calendar import ET

CONDOR = {"structure": "Iron condor", "mode": "IV Crush", "legs": "+290P -300P -325C +335C", "net_fill": -388.5,
          "net_mid": -396.0, "ev_fill": 56.8, "ev_expiry": 66.3, "p_profit": 0.65, "p_profit_expiry": 0.66,
          "max_loss": 616.7, "max_profit": 383.3, "breakevens": [296.12, 328.88], "stale": False,
          "replay_moves": [], "legs_detail": [
              {"qty": 1, "kind": "P", "strike": 290.0, "bid": 2.21, "ask": 2.26, "mid": 2.235, "stale": False, "iv": 0.342, "oi": 1},
              {"qty": -1, "kind": "P", "strike": 300.0, "bid": 4.35, "ask": 4.45, "mid": 4.4, "stale": False, "iv": 0.328, "oi": 1},
              {"qty": -1, "kind": "C", "strike": 325.0, "bid": 2.81, "ask": 2.9, "mid": 2.855, "stale": False, "iv": 0.267, "oi": 1},
              {"qty": 1, "kind": "C", "strike": 335.0, "bid": 1.03, "ask": 1.09, "mid": 1.06, "stale": False, "iv": 0.261, "oi": 1}]}
RES = {"ticker": "JPM", "company": "JPMorgan", "spot": 311.5, "T1": 0.052, "time_left": 1 / 365,
       "event": {"event_var": 0.0022}, "risk_free": 0.04, "dividend_yield": 0.0, "implied_abs_pct": 3.75,
       "expiry1": "2027-01-15", "enter_by": "2027-01-13T16:00:00-05:00",
       "report": {"report_date": "2027-01-14", "assumed_session": "before open", "reaction_date": "2027-01-14"}}


def _prices(n=300, seed=3):
    days = pd.bdate_range("2025-01-01", periods=n)
    c = 100 * np.exp(np.cumsum(np.random.default_rng(seed).normal(0, 0.012, n)))
    return pd.DataFrame({"Close": c, "High": c * 1.01, "Low": c * 0.99}, index=days)


def test_rsi_bounds_and_extremes():
    up = pd.Series(np.arange(1, 60, dtype=float))
    assert tq.rsi(up) == 100.0
    down = pd.Series(np.arange(60, 1, -1, dtype=float))
    assert tq.rsi(down) < 1
    assert 0 <= tq.rsi(_prices()["Close"]) <= 100


def test_technicals_levels_bracket_price():
    t = tq.technicals(_prices())
    assert t["status"] == "ok"
    assert all(v < t["close"] for v in t["support"]) and all(v > t["close"] for v in t["resistance"])
    assert t["sma200"] is not None and t["low_52w"] <= t["close"] <= t["high_52w"]


def test_strike_context_mentions_levels_between():
    tech = {"status": "ok", "sma20": 305.0, "sma50": None, "sma200": None, "support": [302.0], "resistance": [330.0]}
    lines = tq.strike_context(CONDOR["legs_detail"], tech, 311.5)
    assert any("300 put" in l and "302.00" in l for l in lines)
    assert any("325 call" in l and "no chart level" in l for l in lines)


def test_price_levels_condor_bands():
    rows = {r["label"]: r for r in price_levels(CONDOR, RES, Settings())}
    be, half = rows["break even"], rows["50% of max profit"]
    assert be["low_price"] < half["low_price"] < 311.5 < half["high_price"] < be["high_price"]
    assert be["condition"] == "closes between"
    assert rows["half the max loss"]["low_price"] < be["low_price"]


def test_action_plan_has_rules_and_schedule():
    ap = action_plan(CONDOR, RES, Settings())
    assert [r["rule"] for r in ap["rules"]] == ["Close at the reaction close", "Hold to expiry"]
    assert any("Reaction close" in x["what"] for x in ap["schedule"])
    assert "gap" in ap["gap_note"]

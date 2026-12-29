"""Known answers from a real NTNX trade: spot 54.27, r = 0.04, T1 = 24/365, T2 = 52/365."""
import numpy as np
import pytest

from core.evaluate import pnl_next_close, value_after_crush
from core.event_vol import isolate_event
from core.structures import Leg, Structure, IV_CRUSH, has_naked_short

SPOT, R, T1, T2 = 54.27, 0.04, 24 / 365, 52 / 365
PAST = [5.2, 16.4, -0.9, 8.0, 8.1, 3.7, -7.8, -17.7]


@pytest.fixture
def event():
    return isolate_event(0.6825, T1, 0.542, T2)


@pytest.fixture
def condor():
    def leg(qty, kind, k, bid, ask, iv):
        return Leg(qty, kind, k, bid, ask, (bid + ask) / 2, False, iv, 500)
    return Structure("Iron condor", IV_CRUSH, "Small move", [
        leg(1, "P", 45.0, 0.60, 0.90, 0.698),
        leg(-1, "P", 47.5, 1.10, 1.40, 0.691),
        leg(-1, "C", 62.5, 1.25, 1.50, 0.712),
        leg(1, "C", 65.0, 0.70, 0.95, 0.676),
    ])


def test_event_move(event):
    assert event["method"] == "term structure"
    assert event["base_vol"] == pytest.approx(0.382, abs=0.001)
    assert event["event_sd"] == pytest.approx(0.145, abs=0.001)
    assert event["implied_abs_move"] == pytest.approx(0.116, abs=0.001)
    assert event["unisolated_move"] == pytest.approx(0.140, abs=0.001)


def test_condor_prices(condor):
    assert not has_naked_short(condor.legs)
    assert condor.net("mid") == pytest.approx(-105, abs=0.01)
    assert condor.net("natural") == pytest.approx(-50, abs=0.01)
    max_loss, max_profit = condor.extremes("mid")
    assert max_loss == pytest.approx(145, abs=0.01)
    assert max_profit == pytest.approx(105, abs=0.01)
    bes = condor.breakevens("mid")
    assert bes == pytest.approx([46.45, 63.55], abs=0.005)
    assert [(b / SPOT - 1) * 100 for b in bes] == pytest.approx([-14.4, 17.1], abs=0.05)


def test_fill_between_mid_and_natural(condor):
    # 50% of each half-spread: credit falls from 105 toward 50
    assert -105 < condor.net("fill", 0.5) < -50
    assert condor.net("fill", 0.5) == pytest.approx(-77.5, abs=0.01)


def test_past_moves_at_expiry(condor):
    pnl = condor.payoff_at_expiry(SPOT * (1 + np.array(PAST) / 100), "mid")
    assert int((pnl > 0).sum()) == 7
    assert pnl.mean() == pytest.approx(65, abs=1.0)


@pytest.mark.parametrize("move, expected", [(0.0, 67), (-7.8, 48), (-17.7, -50)])
def test_next_close_after_crush(condor, event, move, expected):
    S = SPOT * (1 + move / 100)
    pnl = pnl_next_close(condor, S, T1, T1 - 1 / 365, event["event_var"], R, basis="mid", commission=0.0)
    assert float(pnl) == pytest.approx(expected, abs=1.5)


def test_commissions_both_ways(condor, event):
    a = pnl_next_close(condor, SPOT, T1, T1 - 1 / 365, event["event_var"], R, basis="mid", commission=0.0)
    b = pnl_next_close(condor, SPOT, T1, T1 - 1 / 365, event["event_var"], R, basis="mid", commission=0.65)
    assert float(a - b) == pytest.approx(0.65 * 4 * 2)


def test_expiry_on_reaction_day_uses_intrinsic(condor, event):
    v = value_after_crush(condor, np.array([SPOT]), T1, 0.0, event["event_var"], R)
    assert float(v[0]) == pytest.approx(0.0)


# ---- the simple-version spec: 50% fills when entering AND exiting, commissions both ways
@pytest.mark.parametrize("move, mid, fill", [(0.0, 62, 7), (-7.8, 43, -12), (-17.7, -55, -111)])
def test_fills_both_ways(condor, event, move, mid, fill):
    S = SPOT * (1 + move / 100)
    tl = T1 - 1 / 365
    at_mid = pnl_next_close(condor, S, T1, tl, event["event_var"], R, basis="mid", commission=0.65)
    at_fill = pnl_next_close(condor, S, T1, tl, event["event_var"], R, basis="fill", fill_share=0.5, commission=0.65)
    assert float(at_mid) == pytest.approx(mid, abs=1.5)
    assert float(at_fill) == pytest.approx(fill, abs=1.5)


def test_good_at_mid_loses_after_fills(condor, event):
    from config import Config
    from core.evaluate import evaluate, prices_from_moves
    tl = T1 - 1 / 365
    S = prices_from_moves(SPOT, PAST)
    assert condor.net("fill", 0.5) == pytest.approx(-77.5, abs=0.01)
    best = pnl_next_close(condor, np.linspace(40, 70, 3001), T1, tl, event["event_var"], R, basis="fill",
                          fill_share=0.5, commission=0.65).max()
    assert float(best) == pytest.approx(8, abs=1.5)
    mid = pnl_next_close(condor, S, T1, tl, event["event_var"], R, basis="mid", commission=0.65).mean()
    fill = pnl_next_close(condor, S, T1, tl, event["event_var"], R, basis="fill", fill_share=0.5,
                          commission=0.65).mean()
    assert float(mid) == pytest.approx(16, abs=2)
    assert float(fill) == pytest.approx(-39, abs=2)
    out = evaluate(condor, SPOT, np.array(PAST * 100), T1, tl, event["event_var"], R, Config(), past_moves_pct=PAST)
    assert out["past_ev"] == pytest.approx(-39, abs=2) and out["ev_fill"] < 0 < out["ev_mid"]


def test_ev_range_uses_the_same_drift_as_ev(condor, event):
    from config import Config
    from core.evaluate import evaluate
    tl = T1 - 1 / 365
    sims = np.array(PAST * 2500)
    flat = evaluate(condor, SPOT, sims, T1, tl, event["event_var"], R, Config(), past_moves_pct=PAST)
    drift = evaluate(condor, SPOT, sims, T1, tl, event["event_var"], R, Config(), past_moves_pct=PAST, pre_sd=0.08)
    # with no drift the past-move EV is the sims' EV; with drift both move together, and EV stays inside its range
    assert flat["past_ev"] == pytest.approx(flat["ev_fill"], abs=0.5)
    assert drift["ev_lo"] <= drift["ev_fill"] <= drift["ev_hi"]
    assert drift["past_ev"] == pytest.approx(drift["ev_fill"], abs=4)


def test_ev_range_uses_the_same_quarter_scale_like_the_sims():
    """OZK, Dec 2026: Januaries moved ~2x the other quarters, so the sims were scaled x1.59, but the EV range
    resampled the raw moves and contradicted the EV. With the mask, each resample redoes the test."""
    import math
    import numpy as np
    from config import Config
    from core.evaluate import evaluate
    from core.models import expected_move
    from core.structures import BIG_MOVE, STRADDLE, Leg, Structure
    cfg = Config()
    jan = [16.2, -5.1, 5.5, 1.9, 7.4, 4.4, 9.7, 0.1]
    other = [2.2, 2.5, 2.2, 11.8, 0.0, 3.8, 4.9, 2.5, -2.0, -1.8, -1.8, -3.1, -4.6, -6.3, 0.6, 4.7, -4.0, -4.5,
             0.3, 0.1, -6.9, -2.1, -1.3, 2.1]
    moves = np.array([(jan[i // 4] if i % 4 == 0 else other[i - i // 4 - 1]) for i in range(32)])
    sq = np.arange(32) % 4 == 0
    m = expected_move(moves, sq, 2.9, "AICc", 20000, 7, 8)
    assert m["seasonal"]["supported"] and m["seasonal"]["scale"] > 1.5
    st = Structure(STRADDLE, BIG_MOVE, "big move", [Leg(1, "C", 45.0, 1.25, 1.45, 1.35, False, 0.25),
                                                   Leg(1, "P", 45.0, 2.1, 2.5, 2.3, False, 0.27)])
    args = (st, 44.21, m["sims"], 54 / 252, 21 / 252, (0.029 / math.sqrt(2 / math.pi)) ** 2, 0.04, cfg)
    raw = evaluate(*args, past_moves_pct=moves, pre_sd=0.06)
    fixed = evaluate(*args, past_moves_pct=moves, pre_sd=0.06, past_sameq=sq)
    assert raw["ev_fill"] > 0 and raw["ev_hi"] < raw["ev_fill"]               # the old contradiction
    assert fixed["ev_lo"] < fixed["ev_fill"] < fixed["ev_hi"]                 # the range now brackets the EV
    assert abs(fixed["past_ev"] - fixed["ev_fill"]) < abs(raw["past_ev"] - raw["ev_fill"])
    # no seasonal pattern: same as before
    flat = evaluate(*args, past_moves_pct=moves, pre_sd=0.06, past_sameq=np.zeros(32, bool))
    assert flat["ev_lo"] == raw["ev_lo"] or abs(flat["past_ev"] - raw["past_ev"]) < 1e-6

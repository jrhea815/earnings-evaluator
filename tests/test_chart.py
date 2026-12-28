"""Rule 2 on made-up price series: trend, hard levels, and each structure's pass and fail."""
import numpy as np
import pytest

from config import Config
from core import chart
from core.structures import CALL_SPREAD, CONDOR, PUT_SPREAD, STRADDLE, STRANGLE, Leg
from tests.helpers import bars, downtrend, range_bound, uptrend

CFG = Config()


def legs(*spec):
    return [Leg(q, k, s, 1, 1.1, 1.05, False, 0.5) for q, k, s in spec]


def test_trend():
    assert chart.analyze(uptrend(), CFG)["trend"] == chart.UP
    assert chart.analyze(downtrend(), CFG)["trend"] == chart.DOWN
    pullback = bars(np.concatenate([np.linspace(50, 100, 250), np.linspace(100, 80, 50)]))
    assert chart.analyze(pullback, CFG)["trend"] == chart.SIDEWAYS        # below the 50 SMA, 50 still above 200


def test_hard_levels():
    ch = chart.analyze(range_bound(), CFG)
    hard = chart.hard_levels(ch)
    assert any(l["kind"] == "sma200" for l in hard)                          # the 200 SMA is always hard
    swings = [l for l in ch["levels"] if l["kind"] == "swing"]
    top = max(swings, key=lambda l: l["price"])
    assert top["price"] == pytest.approx(105, abs=0.5) and top["hard"] and top["why"].endswith("touches")


def test_lone_swing_is_soft_and_confluence_makes_hard():
    close = np.concatenate([np.linspace(60, 80, 150), np.linspace(80, 70, 30), np.linspace(70, 90, 120)])
    ch = chart.analyze(bars(close), CFG)
    swing80 = [l for l in ch["levels"] if l["kind"] == "swing" and abs(l["price"] - 80.2) < 1]
    assert swing80 and not any(l["why"].endswith("touches") and l["hard"] for l in swing80)
    # a soft level within 0.5 ATR of a different kind of level becomes hard; same kind does not
    lv = [{"price": 100.0, "kind": "swing", "label": "swing level", "hard": False, "why": "1 touches"},
          {"price": 100.8, "kind": "sma50", "label": "50-day SMA", "hard": False, "why": "tested 0x"},
          {"price": 120.0, "kind": "swing", "label": "swing level", "hard": False, "why": "2 touches"},
          {"price": 120.5, "kind": "swing", "label": "swing level", "hard": False, "why": "1 touches"}]
    chart.mark_confluence(lv, 2.0, 0.5)
    assert [l["hard"] for l in lv] == [True, True, False, False]
    assert lv[0]["why"] == "next to the 50-day SMA"


def test_sma_tests_counted():
    n = 200
    close = 100 + 0.2 * np.arange(n)
    sma50 = np.convolve(close, np.ones(50) / 50, mode="full")[:n]
    lows = close * 0.997
    dips = [140, 160, 180]
    for k in dips:                                   # wick down to just above the 50 SMA, close stays above
        lows[k] = sma50[k] + 0.1
    p = bars(close, lows=lows)
    a = chart.atr(p)
    assert chart.sma_tests(p, 50, a, 0.25, 126) == 3
    lows2 = close * 0.997
    lows2[160] = sma50[160] + 0.1
    assert chart.sma_tests(bars(close, lows=lows2), 50, chart.atr(bars(close, lows=lows2)), 0.25, 126) == 1


def test_call_debit_spread_rule():
    up, down = chart.analyze(uptrend(), CFG), chart.analyze(downtrend(), CFG)
    L = legs((1, "C", 100), (-1, "C", 110))
    ok = chart.check(CALL_SPREAD, 100, [103.0], L, up, CFG)
    assert ok["ok"] and ok["text"].startswith("Uptrend. Above rising 50-day SMA")
    bad = chart.check(CALL_SPREAD, 50, [52.0], L, down, CFG)
    assert not bad["ok"] and "uptrend" in bad["reason"]


def test_put_debit_spread_rule():
    up, down = chart.analyze(uptrend(), CFG), chart.analyze(downtrend(), CFG)
    L = legs((1, "P", 50), (-1, "P", 45))
    assert chart.check(PUT_SPREAD, 50, [48.0], L, down, CFG)["ok"]
    assert not chart.check(PUT_SPREAD, 100, [97.0], L, up, CFG)["ok"]


def test_debit_spread_breakeven_past_hard_resistance_fails():
    ch = chart.analyze(range_bound(), CFG)          # sideways, hard swing highs near 105
    spot = ch["close"]
    sup = chart.next_hard(ch, spot, -1)
    assert sup is not None
    L = legs((1, "C", 100), (-1, "C", 110))
    res = chart.check(CALL_SPREAD, spot, [107.0], L, ch, CFG)
    assert not res["ok"]


def test_condor_rule():
    ch = chart.analyze(range_bound(), CFG)
    spot = ch["close"]
    wide = legs((1, "P", 87.5), (-1, "P", 90), (-1, "C", 110), (1, "C", 112.5))
    res = chart.check(CONDOR, spot, [91.0, 109.0], wide, ch, CFG)
    assert res["ok"] and res["support"]["price"] < spot < res["resistance"]["price"]
    tight = legs((1, "P", 97), (-1, "P", 99.5), (-1, "C", 101.5), (1, "C", 104))
    assert not chart.check(CONDOR, spot, [99.0, 102.0], tight, ch, CFG)["ok"]


@pytest.mark.parametrize("name", [STRADDLE, STRANGLE])
def test_long_vol_rule(name):
    up = chart.analyze(uptrend(), CFG)
    L = legs((1, "C", 100), (1, "P", 100))
    assert chart.check(name, 100, [92.0, 108.0], L, up, CFG)["ok"]       # nothing above the highs
    rb = chart.analyze(range_bound(), CFG)
    blocked = chart.check(name, rb["close"], [92.0, 108.0], L, rb, CFG)
    assert not blocked["ok"] and "both" in blocked["reason"]

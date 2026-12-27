import numpy as np
import pandas as pd
import pytest

from core.chain import build_flow, flow_lean, max_pain, put_call, tidy, unusual
from core.evaluate import evaluate
from core.ranking import GOOD, THIN, UNTRADEABLE, liquidity_tier, rank, ratios
from core.settings import Settings
from core.structures import BIG_MOVE, DIRECTIONAL, IV_CRUSH, build_structures, has_naked_short

from conftest import synthetic_chain

S = Settings()
SPOT, T1, R = 54.27, 24 / 365, 0.04


def test_all_structures_defined_risk(chain):
    calls, puts = chain
    sts = build_structures(calls, puts, SPOT, 0.116, T1, R, S, p_up=0.7)
    names = {st.name for st in sts}
    assert {"Iron condor", "Iron butterfly", "Long straddle", "Long strangle", "Reverse iron condor",
            "Call debit spread"} <= names
    assert "Put debit spread" not in names
    assert sum(st.name == "Iron condor" for st in sts) == 2          # two wing widths side by side
    for st in sts:
        assert not has_naked_short(st.legs), st.name
        if st.mode == IV_CRUSH:
            assert st.net() < 0
        else:
            assert st.net() > 0


def test_narrow_wings_cut_max_loss(chain):
    calls, puts = chain
    condors = [st for st in build_structures(calls, puts, SPOT, 0.116, T1, R, S) if st.name == "Iron condor"]
    narrow, wide = sorted(condors, key=lambda st: st.extremes()[0])
    assert narrow.extremes()[0] < wide.extremes()[0]


def test_no_directional_without_lean(chain):
    calls, puts = chain
    names = {st.name for st in build_structures(calls, puts, SPOT, 0.116, T1, R, S, p_up=0.5)}
    assert not names & {"Call debit spread", "Put debit spread"}


def test_naked_short_detected():
    from core.structures import Leg
    spread = [Leg(-1, "C", 60, 1, 1.2, 1.1, False), Leg(1, "C", 55, 3, 3.2, 3.1, False)]
    assert not has_naked_short(spread)                                   # bull call spread: defined risk
    naked = [Leg(-1, "C", 60, 1, 1.2, 1.1, False), Leg(1, "P", 50, 1, 1.2, 1.1, False)]
    assert has_naked_short(naked)                                        # a put doesn't cover a short call
    ratio = [Leg(-2, "P", 45, 1, 1.2, 1.1, False), Leg(1, "P", 50, 3, 3.2, 3.1, False)]
    assert has_naked_short(ratio)                                        # 2 short vs 1 long


def test_liquidity_tiers():
    assert liquidity_tier(8, 150, S) == GOOD
    assert liquidity_tier(20, 150, S) == THIN
    assert liquidity_tier(30, 150, S) == UNTRADEABLE
    assert liquidity_tier(5, 50, S) == UNTRADEABLE
    assert liquidity_tier(float("nan"), 500, S) == UNTRADEABLE


def test_ratio_labels_and_disagreement():
    r = ratios(11.6, 8.0, 12.0, S)
    assert r["ratio_label"] == "rich" and r["ratio_sameq_label"] == "fair" and r["ratios_disagree"]


def _candidate(ticker, calls, puts, ratio, stale=False, n_moves=20, tier=GOOD, p_exceed=0.5):
    if stale:
        calls = calls.assign(bid=0.0, ask=0.0)
        puts = puts.assign(bid=0.0, ask=0.0)
    sts = build_structures(calls, puts, SPOT, 0.116, T1, R, S)
    rng = np.random.default_rng(0)
    sims = rng.laplace(0, 3.0 if ratio > 1 else 25.0, 5000)        # small moves favor crush, big favor long vol
    trades = [evaluate(st, SPOT, sims, T1, T1 - 1 / 365, 0.0218, R, S, past_moves_pct=sims[:12],
                       sameq_moves_pct=sims[:8]) for st in sts]
    return {"ticker": ticker, "n_moves": n_moves, "model_ok": n_moves >= 8, "tier": tier, "ratio": ratio,
            "p_exceed": p_exceed, "enter_by": None, "error": None, "implied_abs_pct": 11.6,
            "expected_abs_pct": 11.6 / ratio, "trades": [t for t in trades if t]}


def test_stale_quotes_never_ranked(chain):
    calls, puts = chain
    good = _candidate("GOOD", calls, puts, 1.5)
    stale = _candidate("STALE", calls, puts, 1.5, stale=True)
    assert stale["trades"] and all(t["stale"] for t in stale["trades"])   # still shown...
    out = rank([good, stale], S)
    tickers = [c["ticker"] for c in out["cards"][IV_CRUSH]]
    assert "GOOD" in tickers and "STALE" not in tickers                   # ...never ranked
    assert out["status"]["STALE"][IV_CRUSH] == "failed: no stale legs"
    assert [c["ev_rank"] for c in out["cards"][IV_CRUSH]] == list(range(1, len(tickers) + 1))


def test_gates_and_funnel(chain):
    calls, puts = chain
    cands = [_candidate("RICH", calls, puts, 1.5),
             _candidate("FAIR", calls, puts, 1.0),
             _candidate("FEW", calls, puts, 1.5, n_moves=5),
             _candidate("ILLIQ", calls, puts, 1.5, tier=UNTRADEABLE),
             _candidate("CHEAP", calls, puts, 0.6, p_exceed=0.6)]
    out = rank(cands, S)
    assert [c["ticker"] for c in out["cards"][IV_CRUSH]] == ["RICH"]
    assert [c["ticker"] for c in out["cards"][BIG_MOVE]] == ["CHEAP"]
    f = dict(out["funnel"][IV_CRUSH])
    assert f["scanned"] == 5 and f["data available"] == 5 and f["8+ past moves"] == 4 and f["liquidity"] == 3
    assert out["status"]["FAIR"][IV_CRUSH].startswith("failed: rich")
    for c in out["cards"][IV_CRUSH] + out["cards"][BIG_MOVE]:
        assert c["trade"]["ev_fill"] > 0 and not c["trade"]["stale"]


def test_empty_result_is_fine():
    out = rank([], S)
    assert out["cards"][IV_CRUSH] == [] and out["cards"][BIG_MOVE] == []


def test_ranked_on_fill_not_mid(chain):
    calls, puts = chain
    c = _candidate("X", calls, puts, 1.5)
    for t in c["trades"]:
        assert t["ev_fill"] <= t["ev_mid"] + 1e-9
        assert t["ev_natural"] <= t["ev_fill"] + 1e-9
        assert t["ev_per_risk"] == pytest.approx(t["ev_fill"] / t["max_loss"])


# ---------------------------------------------------------------- chain tools
def test_chain_tools():
    calls = pd.DataFrame({"strike": [90, 100, 110], "bid": [11, 3, 0], "ask": [11.4, 3.2, 0],
                          "lastPrice": [11.2, 3.1, 0.4], "volume": [10, 500, 300], "openInterest": [100, 200, 0]})
    puts = pd.DataFrame({"strike": [90, 100, 110], "bid": [0.5, 2.8, 10.5], "ask": [0.6, 3.0, 11.0],
                         "lastPrice": [0.55, 2.95, 10.6], "volume": [400, 100, 5], "openInterest": [1000, 300, 50]})
    c, p = tidy(calls, 100), tidy(puts, 100)
    assert bool(c.loc[c["strike"] == 110, "stale"].iloc[0])
    assert max_pain(c, p) == 100
    pc = put_call(c, p)
    assert pc["pc_volume"] == pytest.approx(505 / 810)
    flow = build_flow([("2026-01-16", calls, puts)], 100)
    u = unusual(flow, min_volume=100, vol_oi=1.0, min_premium=1_000)
    assert set(zip(u["type"], u["strike"])) == {("call", 100), ("call", 110)}
    assert flow_lean(flow)["lean"] in ("BULLISH", "BEARISH", "MIXED")


def test_pre_report_drift_hurts_short_premium(chain):
    calls, puts = chain
    st = [x for x in build_structures(calls, puts, SPOT, 0.116, T1, R, S) if x.name == "Iron butterfly"][0]
    sims = np.random.default_rng(1).laplace(0, 4.0, 5000)
    now = evaluate(st, SPOT, sims, T1, T1 - 1 / 365, 0.0218, R, S, pre_sd=0.0)
    early = evaluate(st, SPOT, sims, T1, T1 - 1 / 365, 0.0218, R, S, pre_sd=0.08)
    assert early["ev_fill"] < now["ev_fill"] and early["p_profit"] < now["p_profit"]

"""Which structures are considered, how they are built, and that every leg needs a live two-sided quote."""
import math

import pandas as pd
import pytest

from config import Config
from core.structures import (CALL_SPREAD, CONDOR, PUT_SPREAD, STRADDLE, STRANGLE, build_structures, candidates,
                             has_naked_short)
from tests.conftest import synthetic_chain

CFG = Config()


@pytest.mark.parametrize("ratio, p_up, want", [
    (1.3, 0.5, [CONDOR]), (0.7, 0.5, [STRADDLE, STRANGLE]), (1.0, 0.62, [CALL_SPREAD]),
    (1.0, 0.38, [PUT_SPREAD]), (1.0, 0.5, []), (1.3, 0.65, [CONDOR, CALL_SPREAD]), (float("nan"), float("nan"), [])])
def test_candidates(ratio, p_up, want):
    assert candidates(ratio, p_up, CFG) == want


def test_build_all_four_kinds_defined_risk():
    calls, puts = synthetic_chain()
    names = [CONDOR, STRADDLE, STRANGLE, CALL_SPREAD, PUT_SPREAD]
    sts, probs = build_structures(calls, puts, 54.27, 0.116, 24 / 365, 0.04, CFG, names)
    got = [s.name for s in sts]
    assert got.count(CONDOR) >= 2                       # two or more wing widths
    assert {STRADDLE, STRANGLE, CALL_SPREAD, PUT_SPREAD} <= set(got)
    assert all(not has_naked_short(s.legs) for s in sts)
    for s in sts:
        assert (s.net("mid") < 0) == (s.name == CONDOR)  # condors collect a credit, the rest pay a debit


def test_leg_without_live_quote_drops_the_structure():
    calls, puts = synthetic_chain()
    k = float(calls["strike"].iloc[(calls["strike"] - 54.27).abs().argmin()])
    calls.loc[calls["strike"] == k, ["bid", "ask"]] = [0.0, 0.0]     # last price only
    sts, probs = build_structures(calls, puts, 54.27, 0.116, 24 / 365, 0.04, CFG, [STRADDLE])
    assert sts == [] and any("live bid and ask" in p for p in probs)

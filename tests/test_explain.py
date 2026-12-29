import copy

import pandas as pd
import pytest

from config import Config
from core import explain, pipeline
from core import trading_calendar as tc
from core.structures import CONDOR
from tests.mock_provider import AS_OF, REPORT, MockData

CFG = Config()


@pytest.fixture(scope="module")
def card():
    row = {"ticker": "MOCK", "company": "Mock Inc", "report_date": REPORT, "when": "after close", "market_cap": 1e10}
    c = pipeline.analyze_ticker(row, MockData(event_vol=0.6), CFG, as_of=AS_OF,
                                now=pd.Timestamp("2026-11-10 10:30", tz=tc.ET))["card"]
    assert c
    return c


def test_timing_explains_every_time(card):
    t = dict(explain.timing(card, CFG))
    assert list(t) == ["Enter by", "Place at 9:45 AM", "Check at 11:00 AM", "Final exit 3:45 PM"]
    assert "after the close" in t["Enter by"] and "Fri Nov 13" in t["Enter by"] and "Thu Nov 12" in t["Enter by"]
    assert f"pay ${card['net_fill'] / 100:,.2f} or less" in t["Enter by"]
    assert "gets out" in t["Check at 11:00 AM"] and f"±{card['implied_pct'] / 2:.1f}%" in t["Check at 11:00 AM"]
    assert "overnight gap risk" in t["Final exit 3:45 PM"] and "half day" not in t["Final exit 3:45 PM"]


def test_before_open_over_a_holiday_and_half_day(card):
    c = copy.deepcopy(card)
    c["report"].update(date="2027-01-19", session="before open")       # MLK Monday in between
    c["enter_by"] = "2027-01-15T15:45:00-05:00"
    c["plan"].update(reaction_day="2027-01-19")
    assert "closed on the days in between" in explain.timing(c, CFG)[0][1]
    c["plan"].update(reaction_day="2026-11-27", final_exit="2026-11-27T12:45:00-05:00",
                     place="2026-11-27T09:45:00-05:00", check="2026-11-27T11:00:00-05:00")
    assert "half day" in explain.timing(c, CFG)[-1][1]


def test_drivers(card):
    d = " ".join(explain.drivers(card, CFG))
    assert f"{card['implied_pct']:.1f}% move" in d and f"{card['ratio']:.2f}" in d and "Chart." in d
    assert ("Thin edge" in d) == bool(card["thin_edge"])
    c = dict(card, structure=CONDOR, thin_edge=True)
    d = " ".join(explain.drivers(c, CFG))
    assert "Why an iron condor" in d and "between $" in d and "Thin edge" in d

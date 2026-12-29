"""One ticker end to end on mock data, the ranking, and In play freezing."""
import copy

import pandas as pd
import pytest

from config import Config
from core import inplay, pipeline, ranking
from core import trading_calendar as tc
from tests.mock_provider import AS_OF, REPORT, MockData

CFG = Config()
ROW = {"ticker": "MOCK", "company": "Mock Inc", "report_date": REPORT, "when": "after close", "market_cap": 1e10}
NOW = pd.Timestamp("2026-11-10 10:30", tz=tc.ET)


def run(row=ROW, now=NOW, **kw):
    return pipeline.analyze_ticker(row, MockData(**kw), CFG, as_of=AS_OF, now=now)


def test_card_has_everything_the_page_needs():
    c = run(event_vol=0.6)["card"]
    assert c is not None
    for k in ("structure", "legs", "expiry", "enter_by", "net_fill", "max_loss", "ev", "ev_per_risk", "p_profit",
              "why", "chart_text", "plan", "thin_edge"):
        assert k in c, k
    assert c["ev"] > 0 and c["why"].startswith("Options price a ")
    plan = c["plan"]
    assert plan["take_profit"]["limit"] > 0 and plan["check"] and plan["final_exit"]
    assert pd.Timestamp(plan["final_exit"]) == pd.Timestamp("2026-11-13 15:45", tz=tc.ET)   # reaction Fri 11-13
    assert any(line[0] == "Final exit" for line in plan["lines"])


@pytest.mark.parametrize("kw, row, rule", [
    ({"fail": ("history",)}, ROW, pipeline.R_DATA),
    ({"stale": True}, ROW, pipeline.R_LIQUID),
    ({}, {**ROW, "when": "unknown"}, pipeline.R_CONFIRMED),
    ({}, {**ROW, "report_date": pd.Timestamp("2026-11-11")}, pipeline.R_CONFIRMED),     # sources disagree
    ({"event_vol": 1.4}, ROW, pipeline.R_CHART),
])
def test_skip_rules(kw, row, rule):
    r = run(row=row, **kw)
    assert r["card"] is None and r["skip"]["rule"] == rule


def test_entry_window_closed():
    late = pd.Timestamp("2026-11-12 16:30", tz=tc.ET)
    assert run(now=late, event_vol=0.6)["skip"]["rule"] == pipeline.R_WINDOW


def card(t, ev_per_risk, thin=False, enter_by="2026-11-12T16:00:00-05:00", last="2026-11-13T15:45:00-05:00"):
    return {"ticker": t, "ev_per_risk": ev_per_risk, "thin_edge": thin, "enter_by": enter_by,
            "report": {"date": "2026-11-12"}, "plan": {"last_exit": last}}


def test_rank_thin_edge_below_and_funnel():
    results = [{"ticker": "A", "card": card("A", 0.05, thin=True), "skip": None},
               {"ticker": "B", "card": card("B", 0.02), "skip": None},
               {"ticker": "C", "card": card("C", 0.10), "skip": None},
               {"ticker": "D", "card": None, "skip": {"rule": pipeline.R_EV, "why": "EV -3"}},
               {"ticker": "E", "card": None, "skip": {"rule": pipeline.R_DATA, "why": "x"}}]
    out = ranking.rank(results, CFG)
    assert [c["ticker"] for c in out["cards"]] == ["C", "B", "A"]
    assert [s["ticker"] for s in out["skipped"]] == ["E", "D"]
    f = {x["rule"]: x for x in out["funnel"]}
    assert f[pipeline.R_DATA]["removed"] == 1 and f[pipeline.R_EV]["removed"] == 1
    assert out["funnel"][-1]["left"] == 3


def test_rank_caps_at_five():
    results = [{"ticker": str(i), "card": card(str(i), i / 100), "skip": None} for i in range(8)]
    assert len(ranking.rank(results, CFG)["cards"]) == 5


def test_card_frozen_in_play_after_report_even_when_new_scan_runs():
    held = card("XYZ", 0.12)
    held["legs"] = [{"strike": 100}]
    prev = {"meta": {"created": "2026-11-12T15:00:00-05:00"}, "cards": [held, card("NOT", 0.3, enter_by="2026-11-20T16:00:00-05:00")],
            "in_play": []}
    after = pd.Timestamp("2026-11-13 10:30", tz=tc.ET)
    frozen = inplay.carry(prev, after)
    assert [c["ticker"] for c in frozen] == ["XYZ"] and frozen[0]["legs"] == [{"strike": 100}]
    assert frozen[0]["frozen_at"] == "2026-11-12T15:00:00-05:00"
    # the next scan carries it again, unchanged, until its last exit
    nxt = {"meta": {"created": "2026-11-13T10:30:00-05:00"}, "cards": [], "in_play": copy.deepcopy(frozen)}
    again = inplay.carry(nxt, pd.Timestamp("2026-11-13 15:00", tz=tc.ET))
    assert again == frozen
    assert inplay.carry(nxt, pd.Timestamp("2026-11-13 15:46", tz=tc.ET)) == []


def test_split_moves_passed_cards_to_in_play_between_scans():
    snap = {"cards": [card("A", 0.1, enter_by="2026-11-12T16:00:00-05:00"),
                      card("B", 0.1, enter_by="2026-11-19T16:00:00-05:00", last="2026-11-20T15:45:00-05:00")],
            "in_play": []}
    live, play = inplay.split(snap, pd.Timestamp("2026-11-13 09:00", tz=tc.ET))
    assert [c["ticker"] for c in live] == ["B"] and [c["ticker"] for c in play] == ["A"]


def test_enter_by_is_3_45_pm():
    c = run(event_vol=0.6)["card"]
    assert pd.Timestamp(c["enter_by"]) == pd.Timestamp("2026-11-12 15:45", tz=tc.ET)


def test_size_buckets_edges():
    from config import size_bucket, size_label
    assert [size_bucket(x) for x in (40, 150, 150.01, 600, 601, 1500, 1501, 9000)] == \
        ["micro", "micro", "small", "small", "mid", "mid", "large", "large"]
    assert size_label("micro") == "Micro (up to $150)" and size_label("large") == "Large ($1,500+)"
    assert size_label("small") == "Small ($150 to $600)"


def test_one_card_per_size_and_type_per_ticker():
    r = run(event_vol=0.6)
    sizes = [(c["size"], c["structure"]) for c in r["cards"]]
    assert r["card"] is r["cards"][0] and len(sizes) == len(set(sizes)) >= 1
    for c in r["cards"]:
        from config import size_bucket
        assert size_bucket(c["max_loss"]) == c["size"] and c["ev"] > 0


def sized(t, size, epr, legs=1):
    c = card(t, epr)
    c.update(size=size, legs=[{"kind": "C", "strike": 100 + legs, "qty": 1}], expiry="2026-11-20")
    return c


def test_rank_by_size_and_in_play_from_any_size():
    small_a, large_a = sized("A", "small", 0.05, 1), sized("A", "large", 0.20, 2)
    results = [{"ticker": "A", "card": large_a, "cards": [large_a, small_a], "skip": None},
               {"ticker": "B", "card": sized("B", "small", 0.10), "cards": [sized("B", "small", 0.10)], "skip": None}]
    out = ranking.rank(results, CFG)
    assert [c["ticker"] for c in out["cards"]] == ["A", "B"]
    assert [c["ticker"] for c in out["by_size"]["small"]] == ["B", "A"] and out["by_size"]["micro"] == []
    snap = {"cards": out["cards"], "by_size": out["by_size"], "in_play": []}
    live, _ = inplay.split(snap, pd.Timestamp("2026-11-12 09:00", tz=tc.ET), "small")
    assert [c["ticker"] for c in live] == ["B", "A"] and live[1]["size"] == "small"
    # after enter-by, A's small card goes to In play even though the overall list showed A's large card
    frozen = inplay.carry({"meta": {}, **snap}, pd.Timestamp("2026-11-12 16:30", tz=tc.ET))
    assert sorted((c["ticker"], c["size"]) for c in frozen) == [("A", "large"), ("A", "small"), ("B", "small")]

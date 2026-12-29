"""The scanner end to end on mock data: snapshot, picks.csv only during market hours, In play across scans."""
import argparse

import pandas as pd

from core import picks, snapshot
from core import trading_calendar as tc
from scanner import run
from tests.mock_provider import AS_OF, REPORT, MockData


def args(**kw):
    base = dict(start=None, days=None, tickers=None, max=None, no_log=False)
    return argparse.Namespace(**{**base, **kw})


def fake_calendar(day, min_cap):
    if pd.Timestamp(day) == REPORT:
        return [{"ticker": "MOCK", "company": "Mock Inc", "report_date": REPORT.date(), "when": "after close",
                 "market_cap": 5e10}], "Nasdaq", []
    return [], "Nasdaq", []


def test_scan_writes_snapshot_and_logs_only_in_market_hours(tmp_path, monkeypatch):
    monkeypatch.setattr(run, "calendar_day", fake_calendar)
    lines = []
    open_now = pd.Timestamp("2026-11-10 10:30", tz=tc.ET)
    assert run.scan(args(), tmp_path, MockData(event_vol=0.6), now=open_now, log=lines.append) == 0
    snap, _ = snapshot.latest(tmp_path)
    first_pool = snap["pool"]
    assert snap["meta"]["n_scanned"] == 1 and snap["meta"]["n_trades"] == 1 and not snap["meta"]["indicative"]
    assert len(picks.load(tmp_path / "picks.csv")) == len(snap["pool"]) >= 1   # every trade that passed both rules
    assert any("1 reports scanned, 1 trades" in l for l in lines)
    assert any(l.startswith("1  MOCK") for l in "\n".join(lines).split("\n"))
    # an evening scan is indicative and appends nothing
    closed = pd.Timestamp("2026-11-10 20:00", tz=tc.ET)
    run.scan(args(), tmp_path, MockData(event_vol=0.6), now=closed, log=lines.append)
    snap, _ = snapshot.latest(tmp_path)
    assert snap["meta"]["indicative"] and len(picks.load(tmp_path / "picks.csv")) == len(first_pool)


def test_card_moves_to_in_play_and_stays_frozen(tmp_path, monkeypatch):
    monkeypatch.setattr(run, "calendar_day", fake_calendar)
    run.scan(args(), tmp_path, MockData(event_vol=0.6), now=pd.Timestamp("2026-11-12 15:00", tz=tc.ET),
             log=lambda m: None)
    first, _ = snapshot.latest(tmp_path)
    card = first["cards"][0]
    # after the report, a new scan with different market data: the card is carried unchanged
    run.scan(args(), tmp_path, MockData(event_vol=0.9, spot=90), now=pd.Timestamp("2026-11-13 10:30", tz=tc.ET),
             log=lambda m: None)
    second, _ = snapshot.latest(tmp_path)
    assert second["cards"] == [] and second["pool"] == [] and {c["ticker"] for c in second["in_play"]} == {"MOCK"}
    frozen = [{k: v for k, v in c.items() if k != "frozen_at"} for c in second["in_play"]]
    assert card in frozen and len(frozen) == len(first["pool"])
    # the page shows the one card per ticker that it showed before entry
    from core import inplay
    _, play = inplay.split(second, pd.Timestamp("2026-11-13 10:31", tz=tc.ET))
    assert len(play) == 1 and {k: v for k, v in play[0].items() if k != "frozen_at"} == card


def test_empty_calendar(tmp_path, monkeypatch):
    monkeypatch.setattr(run, "calendar_day", lambda d, c: ([], "Nasdaq", []))
    lines = []
    run.scan(args(), tmp_path, MockData(), now=pd.Timestamp("2026-11-10 10:30", tz=tc.ET), log=lines.append)
    snap, _ = snapshot.latest(tmp_path)
    assert snap["cards"] == [] and snap["meta"]["n_scanned"] == 0
    assert any("0 reports scanned, 0 trades" in l for l in lines)


def test_picks_outcome_filled_after_reaction(tmp_path, monkeypatch):
    monkeypatch.setattr(run, "calendar_day", fake_calendar)
    run.scan(args(), tmp_path, MockData(event_vol=0.6), now=pd.Timestamp("2026-11-10 10:30", tz=tc.ET),
             log=lambda m: None)
    prov = MockData(event_vol=0.6)
    n = picks.fill_outcomes(tmp_path / "picks.csv", prov, pd.Timestamp("2026-11-16 10:30", tz=tc.ET))
    df = picks.load(tmp_path / "picks.csv")
    assert n == len(df) >= 1 and float(df.loc[0, "reaction_close"]) == round(float(prov.px.loc["2026-11-13", "Close"]), 2)


def test_days_clamped():
    assert run.clamp_days(300) == 42 and run.clamp_days(0) == 1 and run.clamp_days(5) == 5

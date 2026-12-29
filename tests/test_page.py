"""The page loads with no snapshot, a stale one, and a normal one (cards, In play, skipped list)."""
import copy
import subprocess
import sys

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from core import snapshot
from core import trading_calendar as tc
from tests.mock_provider import AS_OF, REPORT, MockData

ROOT = snapshot.Path(__file__).resolve().parents[1]


@pytest.fixture
def mock_card():
    from config import Config
    from core.pipeline import analyze_ticker
    row = {"ticker": "MOCK", "company": "Mock Inc", "report_date": REPORT, "when": "after close", "market_cap": 1e10}
    c = analyze_ticker(row, MockData(event_vol=0.6), Config(), as_of=AS_OF,
                       now=pd.Timestamp("2026-11-10 10:30", tz=tc.ET))["card"]
    assert c is not None
    return c


def shift(card, enter_in, last_in, ticker=None):
    c = copy.deepcopy(card)
    now = pd.Timestamp.now(tz=tc.ET)
    c["enter_by"] = (now + enter_in).isoformat()
    c["plan"]["last_exit"] = (now + last_in).isoformat()
    if ticker:
        c["ticker"] = ticker
    return c


def write(tmp_path, created, cards=(), in_play=(), indicative=False, problems=()):
    snap = {"meta": {"created": created.isoformat(), "market_open": not indicative, "indicative": indicative,
                     "n_scanned": 7, "n_trades": len(cards), "problems": list(problems)},
            "cards": list(cards), "in_play": list(in_play),
            "skipped": [{"ticker": "ZZZ", "rule": "liquidity", "why": "ATM spread 40% of mid"}],
            "funnel": [{"rule": "liquidity", "removed": 1, "left": 0}]}
    snapshot.write(snap, created, tmp_path)


def app(tmp_path, monkeypatch):
    monkeypatch.setattr(snapshot, "DATA_DIR", tmp_path)
    at = AppTest.from_file(str(ROOT / "streamlit_app.py"), default_timeout=30)
    at.run()
    assert not at.exception, at.exception
    return at


def text(at) -> str:
    parts = [m.value for m in at.markdown] + [c.value for c in at.caption] + [e.value for e in at.info] + \
            [e.value for e in at.error] + [e.value for e in at.warning]
    return "\n".join(str(p) for p in parts)


def test_empty_snapshot(tmp_path, monkeypatch):
    at = app(tmp_path, monkeypatch)
    assert "No snapshot yet" in text(at) and "not financial advice" in text(at)


def test_stale_snapshot(tmp_path, monkeypatch):
    write(tmp_path, pd.Timestamp.now(tz=tc.ET) - pd.Timedelta(days=6))
    at = app(tmp_path, monkeypatch)
    t = text(at)
    assert "Stale: don't trade from this" in t and "No trades today" in t


def test_normal_snapshot_with_cards_in_play_and_skipped(tmp_path, monkeypatch, mock_card):
    now = pd.Timestamp.now(tz=tc.ET)
    live = shift(mock_card, pd.Timedelta(days=1), pd.Timedelta(days=2))
    held = shift(mock_card, -pd.Timedelta(hours=1), pd.Timedelta(days=1), ticker="HELD")
    held["frozen_at"] = (now - pd.Timedelta(hours=2)).isoformat()
    write(tmp_path, now, cards=[live], in_play=[held], indicative=True, problems=["Nasdaq calendar failed"])
    at = app(tmp_path, monkeypatch)
    t = text(at)
    assert "7 reports scanned, 1 trade" in t and "Stale" not in t and "Indicative" in t
    assert "1 · MOCK" in t and "EXIT PLAN" in t and "Take profit" in t and "Final exit" in t
    assert "In play" in [s.value for s in at.subheader] and "HELD" in t and "frozen at" in t
    assert "Options don't trade overnight" in t and "Data problems: Nasdaq calendar failed" in t
    assert any("Why other names were skipped (1)" in e.label for e in at.expander) and "ZZZ" in t
    labels = [e.label for e in at.expander]
    assert labels.count("What's driving this trade") == 2 and labels.count("Why these times") == 2
    assert "Price vs history" in t and "overnight gap risk" in t
    assert len(at.button) == 2                                           # a Chart button per card
    at.button[0].click().run()
    assert not at.exception


def test_chart_figure_has_labeled_lines(mock_card):
    from ui.chartfig import figure
    fig = figure(mock_card)
    names = {tr.name for tr in fig.data}
    assert {"50-day SMA", "200-day SMA"} <= names
    notes = [a.text for a in fig.layout.annotations]
    assert any(n.startswith("Breakeven") for n in notes) and any(n.startswith("Target") for n in notes)


def test_sidebar_filters_size_and_type(tmp_path, monkeypatch, mock_card):
    from core.structures import CONDOR
    now = pd.Timestamp.now(tz=tc.ET)
    small = shift(mock_card, pd.Timedelta(days=1), pd.Timedelta(days=2), ticker="SML")
    big = shift(mock_card, pd.Timedelta(days=1), pd.Timedelta(days=2), ticker="BIG")
    big_condor = shift(mock_card, pd.Timedelta(days=1), pd.Timedelta(days=2), ticker="BIG")
    small.update(size="small", max_loss=300.0, ev_per_risk=0.10)
    big.update(size="large", max_loss=2400.0, ev_per_risk=0.30)
    big_condor.update(size="small", max_loss=400.0, ev_per_risk=0.05, structure=CONDOR, legs=[
        {"qty": q, "kind": k, "strike": s, "bid": 1, "ask": 1.1, "mid": 1.05}
        for q, k, s in ((1, "P", 90), (-1, "P", 95), (-1, "C", 105), (1, "C", 110))])
    write(tmp_path, now, cards=[big, small])
    snap, _ = snapshot.latest(tmp_path)
    snap["pool"] = [big, small, big_condor]
    snapshot.write(snap, now + pd.Timedelta(seconds=1), tmp_path)
    at = app(tmp_path, monkeypatch)
    t = text(at)
    assert "2 trades" in t and "Showing:" not in t and "(Large)" in t
    at.sidebar.radio[0].set_value("small").run()
    t = text(at)
    assert "2 trades (filtered)" in t and "Showing:** Small ($150 to $600)" in t
    assert "Iron condor" in t and "(Large)" not in t                      # BIG's best small trade is its condor
    at.sidebar.radio[0].set_value("micro").run()
    assert "No trades match these filters" in text(at)
    at.sidebar.radio[0].set_value("any").run()
    pills = at.get("button_group")[0]
    pills.set_value([CONDOR]).run()
    t = text(at)
    assert "1 trade (filtered)" in t and "1 · BIG" in t and "SML" not in t
    at.get("button_group")[0].set_value([]).run()
    assert "No trade types are selected" in text(at)


def test_refresh_button_starts_the_github_scan(tmp_path, monkeypatch):
    from core import github_scan as gh
    write(tmp_path, pd.Timestamp.now(tz=tc.ET))
    started = []
    done = {"status": "completed", "conclusion": "success", "event": "schedule",
            "started": pd.Timestamp.now(tz=tc.ET) - pd.Timedelta(hours=3), "url": "https://x"}
    monkeypatch.setattr(gh, "latest_run", lambda repo, token: done)
    monkeypatch.setattr(gh, "start", lambda repo, token: started.append(repo))
    monkeypatch.setattr(snapshot, "DATA_DIR", tmp_path)
    at = AppTest.from_file(str(ROOT / "streamlit_app.py"), default_timeout=30)
    at.secrets["GITHUB_TOKEN"], at.secrets["GITHUB_REPO"] = "tok", "me/repo"
    at.run()
    assert not at.exception
    btn = next(b for b in at.button if b.label == "Refresh scan")
    assert not btn.disabled
    btn.click().run()
    assert started == ["me/repo"] and "Starting the scan on GitHub" in text(at)
    assert next(b for b in at.button if b.label == "Refresh scan").disabled


def test_no_refresh_button_without_secrets(tmp_path, monkeypatch):
    write(tmp_path, pd.Timestamp.now(tz=tc.ET))
    at = app(tmp_path, monkeypatch)
    assert "GITHUB_TOKEN" in text(at) and not any(b.label == "Refresh scan" for b in at.button)

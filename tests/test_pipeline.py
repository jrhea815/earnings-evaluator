"""End-to-end offline: analyze -> rank -> snapshot -> scorecard, with the mock provider."""
import json

import numpy as np
import pandas as pd
import pytest

from core import scorecard, snapshot
from core.analyze import analyze_ticker
from core.ranking import rank
from core.settings import Settings
from core.trading_calendar import ET
from mock_provider import AS_OF, REPORT, MockData

ROW = {"ticker": "MOCK", "company": "Mock Corp", "report_date": REPORT.date(), "when": "after close",
       "market_cap": 5e9}
NOW = pd.Timestamp("2026-11-10 11:00", tz=ET)


@pytest.fixture(scope="module")
def result():
    return analyze_ticker(ROW, MockData(), Settings(), as_of=AS_OF, now=NOW)


def test_pipeline_end_to_end(result):
    assert result["error"] is None, result["error"]
    assert result["n_moves"] >= 30
    assert result["event"]["method"] == "term structure"
    # the mock's chain was built from base 45% + event vol 95%, so isolation recovers ~45% base vol
    assert result["event"]["base_vol"] == pytest.approx(0.45, abs=0.03)
    assert result["report"]["reaction_date"] == "2026-11-13"
    assert result["tier"] == "Good"
    assert result["model_ok"] and result["model"]["best"]
    names = {t["structure"] for t in result["trades"]}
    assert {"Iron condor", "Iron butterfly", "Long straddle"} <= names
    assert all(t["replay_n"] == result["summary"]["sameq_n"] for t in result["trades"])


def test_one_bad_ticker_does_not_raise():
    res = analyze_ticker({**ROW, "ticker": "BAD"}, MockData(fail={"BAD"}), Settings(), as_of=AS_OF, now=NOW)
    assert res["error"] and "mock" in res["error"]


def test_stale_chain_is_shown_not_ranked():
    res = analyze_ticker(ROW, MockData(stale=True), Settings(), as_of=AS_OF, now=NOW)
    out = rank([res], Settings(), now=NOW)
    assert all(not out["cards"][m] for m in out["cards"])


def test_snapshot_round_trip(tmp_path, result):
    out = rank([result], Settings(), now=NOW)
    snap = {"meta": {"created": NOW.isoformat(), "indicative": False}, "tickers": {"MOCK": result}, "ranking": out}
    path = snapshot.write(snap, NOW, tmp_path)
    back, msg = snapshot.latest(tmp_path)
    assert msg == "" and back["tickers"]["MOCK"]["ticker"] == "MOCK"
    assert path.stat().st_size < 400_000
    inf_trades = [t for t in back["tickers"]["MOCK"]["trades"] if t["structure"] == "Long straddle"]
    assert inf_trades[0]["max_profit"] == float("inf")


def test_missing_snapshot_message(tmp_path):
    snap, msg = snapshot.latest(tmp_path)
    assert snap is None and "scanner.run" in msg


def test_snapshot_pruning(tmp_path):
    for i in range(18):
        snapshot.write({"meta": {}}, pd.Timestamp("2026-11-10 10:00") + pd.Timedelta(minutes=i), tmp_path)
    assert len(snapshot.list_snapshots(tmp_path)) == snapshot.KEEP


def test_scorecard_log_and_settle(result):
    s = Settings()
    out = rank([result], s, now=NOW)
    cards = out["cards"]["IV Crush"] + out["cards"]["Big Move"]
    assert cards, "the mock should produce at least one setup"
    sc = scorecard.log_cards(scorecard.load("does-not-exist.csv"), cards, {"MOCK": result}, "x.json.gz", NOW, s)
    n = len(sc)
    sc = scorecard.log_cards(sc, cards, {"MOCK": result}, "y.json.gz", NOW, s)   # no double logging
    assert len(sc) == n
    # after the reaction close: actual move from closes, result from the model estimate
    later = pd.Timestamp("2026-11-16 10:00", tz=ET)
    sc2, notes = scorecard.settle(sc, MockData(), later)
    assert (sc2["status"] == "settled").all()
    assert (sc2["result_method"] == "model estimate").all()
    assert sc2["actual_move_pct"].notna().all()
    summ = scorecard.summary(sc2, "mode")
    assert summ["n"].sum() == len(sc2)


def test_scanner_cli_offline(tmp_path, monkeypatch, capsys):
    import scanner.run as run
    monkeypatch.setattr(run, "get_provider", lambda *a, **k: MockData())
    monkeypatch.setattr(run.tc, "today_et", lambda: AS_OF)
    rc = run.main(["--tickers", "MOCK", "--data-dir", str(tmp_path), "--no-log"])
    assert rc == 0
    snap, msg = snapshot.latest(tmp_path)
    assert msg == "" and "MOCK" in snap["tickers"]
    text = capsys.readouterr().out
    assert "names left after each gate" in text

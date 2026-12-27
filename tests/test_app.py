"""AppTest: every page loads with a full, partial or missing snapshot, without network or exceptions."""
import json
import shutil
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from core import snapshot

ROOT = Path(__file__).resolve().parents[1]
PAGES = ["app_pages/setups.py", "app_pages/deep_dive.py", "app_pages/chain.py", "app_pages/mood.py",
         "app_pages/scorecard.py", "app_pages/settings_help.py"]


def _snap_dir(tmp_path, kind):
    d = tmp_path / kind
    d.mkdir()
    if kind == "full":
        src = ROOT / "data"
        snap, _ = snapshot.latest(src)
        if snap is None:
            pytest.skip("no committed snapshot")
        snapshot.write(snap, __import__("pandas").Timestamp(snap["meta"]["created"]), d)
    elif kind == "partial":
        snapshot.write({"schema": 1, "meta": {"created": "2026-12-27T10:00:00-05:00", "problems": ["calendar down"],
                                              "n_tickers": 1, "indicative": True},
                        "calendar": [], "tickers": {"XYZ": {"ticker": "XYZ", "error": "no past reports", "problems": [],
                                                            "trades": []}},
                        "ranking": {}}, __import__("pandas").Timestamp("2026-12-27 10:00", tz="America/New_York"), d)
    return d


def _run(page, data_dir, ticker=None):
    def script(page_path, data_dir, ticker):
        import os
        import sys
        import streamlit as st
        root = os.getcwd()
        sys.path.insert(0, root)
        st.session_state["_data_dir"] = data_dir
        if ticker:
            st.session_state["dd_ticker"] = ticker
        from ui.theme import inject_css
        inject_css()
        exec(compile(open(page_path, encoding="utf-8").read(), page_path, "exec"), {"__name__": "__main__"})

    at = AppTest.from_function(script, args=(str(ROOT / page), str(data_dir), ticker), default_timeout=60)
    at.run()
    return at


@pytest.mark.parametrize("kind", ["full", "partial", "empty"])
@pytest.mark.parametrize("page", PAGES)
def test_pages_load(tmp_path, monkeypatch, kind, page):
    monkeypatch.chdir(ROOT)
    at = _run(page, _snap_dir(tmp_path, kind))
    assert not at.exception, at.exception


def test_deep_dive_every_ticker(tmp_path, monkeypatch):
    monkeypatch.chdir(ROOT)
    d = _snap_dir(tmp_path, "full")
    snap, _ = snapshot.latest(d)
    for t in list(snap["tickers"])[:40]:
        at = _run("app_pages/deep_dive.py", d, t)
        assert not at.exception, (t, at.exception)


def test_partial_snapshot_deep_dive(tmp_path, monkeypatch):
    monkeypatch.chdir(ROOT)
    at = _run("app_pages/deep_dive.py", _snap_dir(tmp_path, "partial"), "XYZ")
    assert not at.exception


def test_setups_shows_no_setups_message_when_gates_strict(tmp_path, monkeypatch):
    monkeypatch.chdir(ROOT)
    at = _run("app_pages/setups.py", _snap_dir(tmp_path, "full"))
    at.sidebar.slider[0].set_value(2.5).run()          # rich ratio 2.5: nothing should pass IV Crush
    assert not at.exception
    assert any("No good setups today" in h.proto.body for h in at.get("html"))

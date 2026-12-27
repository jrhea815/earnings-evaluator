"""Run scan from the app: starts `python -m scanner.run` in the background and shows its log while it runs.

The scan is the same code as on a PC. It never runs on page load, only when you press the button.
On Streamlit Community Cloud it writes to a scratch folder (the repo checkout stays clean so the platform can pull new
commits), then commits its files to GitHub when GITHUB_TOKEN and GITHUB_REPO secrets are set. The app shows whichever
snapshot is newest: the scratch folder's or the repo's.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pandas as pd
import streamlit as st

from core import trading_calendar as tc
from ui import data

ROOT = Path(__file__).resolve().parents[1]
STALE_LOCK_S = 45 * 60


def on_cloud() -> bool:
    return str(ROOT).replace("\\", "/").startswith("/mount/src")


def scan_dir() -> Path:
    """Where the button's scan writes: a scratch folder on Cloud, the repo's data/ on a PC."""
    if on_cloud():
        return Path(tempfile.gettempdir()) / "earnings-evaluator-data"
    return data.data_dir()


def _lock(d: Path) -> Path:
    return d / ".scan.lock"


def running(d: Path) -> float | None:
    """Start time (epoch) of a scan in progress, or None. A lock older than 45 minutes is treated as dead."""
    lk = _lock(d)
    try:
        started = float(lk.read_text(encoding="utf-8").strip() or 0)
    except (OSError, ValueError):
        return None
    if time.time() - started > STALE_LOCK_S:
        lk.unlink(missing_ok=True)
        return None
    return started


def seed(src: Path, dst: Path) -> None:
    """Copy the repo's data/ into the scratch folder, file by file, wherever the repo copy is newer (after a pull)."""
    for p in src.rglob("*"):
        rel = p.relative_to(src)
        if not p.is_file() or rel.parts[0] == "cache" or p.name.startswith("."):
            continue
        q = dst / rel
        if not q.exists() or p.stat().st_mtime > q.stat().st_mtime:
            q.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, q)


def start(s, days: int, timing: bool, max_names: int) -> tuple[bool, str]:
    d = scan_dir()
    d.mkdir(parents=True, exist_ok=True)
    if running(d):
        return False, "A scan is already running."
    if d != data.data_dir():
        seed(data.data_dir(), d)
    settings_file = d / ".scan_settings.json"
    settings_file.write_text(json.dumps({**s.to_dict(), "days_ahead": days, "timing_on": timing,
                                         "max_tickers": max_names}), encoding="utf-8")
    secrets = data._secrets()
    env = {**os.environ, **{k: str(v) for k, v in secrets.items() if isinstance(v, (str, int, float, bool))},
           "PYTHONIOENCODING": "utf-8"}
    cmd = [sys.executable, "-W", "ignore", "-m", "scanner.run", "--data-dir", str(d), "--settings", str(settings_file),
           "--lock-file", str(_lock(d))]
    if on_cloud():
        cmd.append("--publish")
    _lock(d).write_text(str(time.time()), encoding="utf-8")
    log = open(d / ".scan.log", "w", encoding="utf-8")
    kw = {"start_new_session": True} if os.name != "nt" else {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
    try:
        subprocess.Popen(cmd, cwd=str(ROOT), stdout=log, stderr=subprocess.STDOUT, env=env, **kw)
    except OSError as e:
        _lock(d).unlink(missing_ok=True)
        return False, f"Could not start the scan: {e}"
    return True, "Scan started."


def log_tail(d: Path, n: int = 14) -> str:
    try:
        lines = (d / ".scan.log").read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    return "\n".join(lines[-n:])


def scan_panel(s) -> None:
    """The Run scan popover and, while a scan runs, a live status box."""
    d = scan_dir()
    busy = running(d)
    with st.popover("Run scan now", icon=":material/refresh:", disabled=bool(busy),
                    help="Pull fresh quotes and rebuild every screen. Takes about 3 minutes, plus about 5 with the "
                         "Before & After Earnings pass."):
        if not tc.market_open(pd.Timestamp.now(tz=tc.ET)):
            st.caption("The market is closed: quotes are stale, so this scan will be indicative and not logged.")
        days = st.number_input("Trading days of reports", 1, 10, int(s.days_ahead))
        max_names = st.number_input("Max names", 10, 400, int(s.max_tickers), 10)
        timing = st.toggle("Include Before & After Earnings (+~5 min)", bool(s.timing_on))
        if on_cloud() and not data._secrets().get("GITHUB_TOKEN"):
            st.caption("No GITHUB_TOKEN secret: results last until the app restarts, and the scorecard won't build "
                       "up. See the README.")
        if st.button("Start scan", type="primary", width="stretch"):
            ok, msg = start(s, int(days), timing, int(max_names))
            (st.success if ok else st.warning)(msg)
            if ok:
                time.sleep(1)
                st.rerun()
    if busy:
        _progress(d)
    else:
        tail = log_tail(d, 3)
        if tail and any(w in tail for w in ("Saving to GitHub failed", "Not saved to GitHub", "Traceback")):
            st.caption("Last scan: " + tail.splitlines()[-1])


@st.fragment(run_every=5)
def _progress(d: Path) -> None:
    started = running(d)
    if not started:
        st.success("Scan finished. Loading the new snapshot…")
        time.sleep(1)
        st.rerun(scope="app")
        return
    mins = (time.time() - started) / 60
    with st.status(f"Scanning… {mins:.0f} min so far. You can leave this page; it keeps running.", expanded=True,
                   state="running"):
        st.code(log_tail(d) or "starting…", language=None)

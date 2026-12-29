"""Display only: the Refresh scan button. It starts the Scan workflow on GitHub (core/github_scan.py) and follows
the run; the page shows the new snapshot once GitHub commits it and Streamlit Cloud pulls it."""
from __future__ import annotations

import pandas as pd
import streamlit as st

from core import github_scan as gh
from core import trading_calendar as tc

KEY = "refresh_started"
SETUP = ("To turn on the Refresh button, add `GITHUB_TOKEN` (a fine-grained GitHub token for this repo only, with "
         "Actions: Read and write) and `GITHUB_REPO` to the app's secrets. See the README.")


def _secrets() -> tuple[str | None, str | None]:
    try:
        return st.secrets.get("GITHUB_REPO"), st.secrets.get("GITHUB_TOKEN")
    except Exception:                       # no secrets file at all
        return None, None


def _clock(t) -> str:
    return pd.Timestamp(t).tz_convert(tc.ET).strftime("%I:%M %p").lstrip("0")


def refresh(snap_created) -> None:
    repo, token = _secrets()
    if not (repo and token):
        st.caption(SETUP)
        return
    started = st.session_state.get(KEY)
    if started is not None and snap_created is not None and pd.Timestamp(snap_created) >= started:
        st.session_state.pop(KEY)           # the new snapshot is on the page
        st.success(f"Updated with the scan from {_clock(snap_created)} ET.", icon=":material/check_circle:")
        started = None
    try:
        run = gh.latest_run(repo, token)
    except gh.GitHubError as e:
        st.caption(f"Refresh unavailable: {e}.")
        return
    waiting = started is not None and (run is None or run["started"] < started - pd.Timedelta(seconds=30))
    active = gh.is_active(run) or (waiting and pd.Timestamp.now(tz=tc.ET) - started < pd.Timedelta(minutes=2))
    st.fragment(run_every=15 if (active or started is not None) else None)(_panel)(repo, token, started)


def _panel(repo: str, token: str, started) -> None:
    try:
        run = gh.latest_run(repo, token)
    except gh.GitHubError as e:
        st.caption(f"Refresh unavailable: {e}.")
        return
    now = pd.Timestamp.now(tz=tc.ET)
    fresh = run is not None and (started is None or run["started"] >= started - pd.Timedelta(seconds=30))
    active = gh.is_active(run) and fresh
    starting = started is not None and not fresh and now - started < pd.Timedelta(minutes=2)
    c1, c2 = st.columns([1, 2], vertical_alignment="center")
    with c1:
        clicked = st.button("Refresh scan", icon=":material/refresh:", disabled=active or starting,
                            help="Runs a new scan on GitHub now. It takes about 5 minutes. Outside market hours "
                                 "the result is labeled Indicative.")
    with c2:
        if starting:
            st.caption("Starting the scan on GitHub…")
        elif active:
            st.caption(f"Scanning on GitHub since {_clock(run['started'])} ET ({run['status'].replace('_', ' ')}). "
                       f"About 5 minutes; the page updates by itself. [Run log]({run['url']})")
        elif started is not None and fresh and run["conclusion"] == "success":
            st.caption(f"Scan finished. Waiting for Streamlit Cloud to pick up the new results (usually under "
                       f"a minute). [Run log]({run['url']})")
            st.rerun()                      # full page: reload the snapshot when it lands
        elif started is not None and fresh and run["status"] == "completed":
            st.session_state.pop(KEY, None)
            st.error(f"The scan failed on GitHub ({run['conclusion']}). The page still shows the last good scan. "
                     f"[Run log]({run['url']})", icon=":material/error:")
        elif started is not None:
            st.session_state.pop(KEY, None)
            st.caption("GitHub hasn't started the scan. Try again in a minute.")
    if clicked:
        try:
            gh.start(repo, token)
        except gh.GitHubError as e:
            st.error(f"Couldn't start the scan: {e}.", icon=":material/error:")
            return
        st.session_state[KEY] = pd.Timestamp.now(tz=tc.ET)
        st.rerun()

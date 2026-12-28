"""Earnings Evaluator: one page. Display only; all logic lives in core/ and scanner/. It only reads the snapshot."""
import sys

import pandas as pd
import streamlit as st

sys.modules.pop("ui.code_reload", None)       # always the newest copy, so the check itself is never stale
from ui import code_reload  # noqa: E402

code_reload.refresh()                           # after a push: reload changed core/ui/... modules, no reboot needed

from config import CONFIG  # noqa: E402
from core import snapshot  # noqa: E402
from core import trading_calendar as tc  # noqa: E402
from ui.page import page  # noqa: E402

st.set_page_config(page_title="Earnings Evaluator", page_icon=":material/insights:", layout="centered",
                   initial_sidebar_state="collapsed")


@st.cache_data(show_spinner=False)
def load(stamp: str):
    return snapshot.latest()


def stamp() -> str:
    try:
        return (snapshot.DATA_DIR / "latest.json").read_text(encoding="utf-8")
    except OSError:
        return ""


try:
    snap, msg = load(stamp())
    page(snap, msg, pd.Timestamp.now(tz=tc.ET), CONFIG)
finally:
    code_reload.stamp()

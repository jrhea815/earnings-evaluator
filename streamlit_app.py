"""Earnings Evaluator: entry point. Display only; all logic lives in core/ and scanner/.

Phase 1 of the simplify branch: the page is rebuilt in Phase 3.
"""
import sys

import streamlit as st

sys.modules.pop("ui.code_reload", None)       # always the newest copy, so the check itself is never stale
from ui import code_reload  # noqa: E402

code_reload.refresh()                           # after a push: reload changed core/ui/... modules, no reboot needed

st.set_page_config(page_title="Earnings Evaluator", page_icon=":material/insights:", layout="centered")
try:
    st.title("Earnings Evaluator")
    st.info("The page is being rebuilt. Research tool, not financial advice.")
finally:
    code_reload.stamp()

"""Earnings Evaluator: entry point. Display only; all logic lives in core/ and scanner/."""
import sys

import streamlit as st

sys.modules.pop("ui.code_reload", None)       # always the newest copy, so the check itself is never stale
from ui import code_reload  # noqa: E402

code_reload.refresh()                           # after a push: reload changed core/ui/... modules, no reboot needed

from ui.theme import footer, inject_css  # noqa: E402

st.set_page_config(page_title="Earnings Evaluator", page_icon=":material/insights:", layout="wide",
                   initial_sidebar_state="auto")
inject_css()

PAGES = {
    "Trade ideas": [
        st.Page("app_pages/setups.py", title="Today's Setups", icon=":material/target:", default=True),
        st.Page("app_pages/deep_dive.py", title="Ticker Deep Dive", icon=":material/query_stats:", url_path="deep-dive"),
        st.Page("app_pages/timing.py", title="Before & After Earnings", icon=":material/event_upcoming:",
                url_path="timing"),
        st.Page("app_pages/chain.py", title="Options Chain", icon=":material/table_chart:", url_path="chain"),
    ],
    "Context and tracking": [
        st.Page("app_pages/mood.py", title="Money vs. Mood", icon=":material/forum:", url_path="mood"),
        st.Page("app_pages/scorecard.py", title="Scorecard", icon=":material/fact_check:", url_path="scorecard"),
        st.Page("app_pages/settings_help.py", title="Settings & Help", icon=":material/tune:", url_path="settings"),
    ],
}
page = st.navigation(PAGES)
try:
    page.run()
    footer()
finally:
    code_reload.stamp()                         # stamp modules in the run that imported them

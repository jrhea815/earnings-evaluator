"""Scorecard: how logged setups actually turned out. Written by the scanner only; this page just reads it."""
from pathlib import Path

import plotly.graph_objects as go
import streamlit as st

from core import scorecard as sc
from core.logs import load_iv, load_straddles
from ui import charts, data
from ui.theme import PLOT, empty, money, note, pct, plot_layout, stat

st.title("Scorecard")
st.caption("Every card shown by a live, market-hours scan is logged by the scanner on your PC and settled after the "
           "reaction close. Indicative (after-hours) scans are never logged.")

d = Path(st.session_state.get("_data_dir", data.DATA_DIR))
df = sc.load(d / "scorecard.csv")
settled = df[df["status"] == "settled"]
open_ = df[df["status"] != "settled"]
quotes = settled[settled["result_method"] == "post-earnings quotes"]

st.html('<div class="ee-hero">' + "".join([
    stat("Logged", str(len(df)), "Setups recorded by live scans."),
    stat("Open", str(len(open_)), "Waiting for the reaction close."),
    stat("Settled", str(len(settled)), "Result known."),
    stat("Settled on real quotes", str(len(quotes)), "Exit valued from post-earnings option quotes. The rest use a "
         "labeled model estimate (no quotes captured)."),
    stat("Hit rate", pct(settled["result"].astype(float).gt(0).mean(), 0, frac=True) if len(settled) else "–",
         "Share of settled setups that made money after costs."),
    stat("Total result", money(settled["result"].astype(float).sum(), True) if len(settled) else "–",
         "Sum per one contract each, after commissions."),
]) + "</div>")

n = len(settled)
if n < 30:
    note(f"{n} settled setup{'s' if n != 1 else ''}. Small samples prove nothing: with under about 30 results a hit rate "
         "can swing 20 points either way by luck. Read the intervals, not the averages.")

if not len(df):
    empty("Nothing logged yet. The first entries appear after a scan during market hours (scan.bat on weekdays).")
else:
    tabs = st.tabs(["By mode", "By structure", "By liquidity", "By price label", "Open", "Settled"])
    for tab, col in zip(tabs[:4], ["mode", "structure", "tier", "price_bucket"]):
        with tab:
            summ = sc.summary(df, col)
            if summ.empty:
                empty("No settled setups yet.")
                continue
            st.dataframe(summ, hide_index=True, column_config={
                "hit_rate": st.column_config.NumberColumn("Hit rate", format="percent"),
                "hit_lo": st.column_config.NumberColumn("90% low", format="percent"),
                "hit_hi": st.column_config.NumberColumn("90% high", format="percent"),
                "avg_result": st.column_config.NumberColumn("Avg result", format="$%.0f"),
                "avg_ev": st.column_config.NumberColumn("Avg predicted EV", format="$%.0f")})
            fig = go.Figure()
            fig.add_bar(x=summ[col], y=summ["avg_ev"], name="Predicted EV", marker_color=PLOT["grey"])
            fig.add_bar(x=summ[col], y=summ["avg_result"], name="Actual result", marker=dict(
                color=PLOT["good"], pattern=dict(shape="/")))
            fig.update_layout(barmode="group", title=dict(text="Predicted vs actual, per contract", font=dict(size=13)))
            fig.update_yaxes(tickprefix="$")
            charts.show(plot_layout(fig, 300), key=f"sc_{col}")
    with tabs[4]:
        if len(open_):
            st.dataframe(open_[["logged_at", "mode", "ticker", "report_date", "structure", "legs", "net_entry",
                                "max_loss", "ev_fill"]], hide_index=True)
        else:
            empty("No open setups.")
    with tabs[5]:
        if len(settled):
            st.dataframe(settled[["ticker", "report_date", "mode", "structure", "ev_fill", "actual_move_pct", "result",
                                  "result_method"]], hide_index=True)
        else:
            empty("Nothing settled yet.")

st.subheader("Paper screener log")
sl = load_straddles(d / "straddle_log.csv")
iv = load_iv(d / "iv_history.csv")
done = sl[sl["y_mid"].notna()]
st.html('<div class="ee-hero">' + "".join([
    stat("Straddle entries (t−1)", str(len(sl)), "Every paper-eligible name, logged by live scans after 2:30 PM ET."),
    stat("With exits (t+1)", str(len(done)), "Short-straddle return at mid = (entry − exit) ÷ entry."),
    stat("Avg return at mid", pct(done["y_mid"].mean(), 1, True, frac=True) if len(done) else "–",
         "Before spreads and commissions. The paper finds selling every straddle loses after costs."),
    stat("IV readings", str(len(iv)), "30-day ATM IV per name per day; feeds the 5-session IV change feature."),
]) + "</div>")
st.caption("A fitted model may replace the paper heuristic only once this log is large and passes a walk-forward test.")

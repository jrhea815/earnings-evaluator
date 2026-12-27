"""Before & After Earnings: pre-earnings long straddle (Gao, Xing & Zhang) and the HV-IV timing tag (Chung & Louis)."""
import math

import pandas as pd
import streamlit as st

from core import timing
from ui import data
from ui.theme import empty, esc, funnel_html, money, note, stat

snap, msg = data.load_snapshot()
s = data.settings()

st.title("Before & After Earnings")
st.caption("Two research screens from published studies, run on the scan's quotes. Paper heuristic, not fitted: we "
           "have no historical option prices, so nothing here is backtested and it never changes the main ranking.")
if snap is None:
    empty(f"No snapshot yet. {msg} Run `python -m scanner.run` on your PC to create one.")
    st.stop()
tm = snap.get("timing")
if not tm:
    empty("This snapshot has no before/after-earnings pass. It runs with each calendar scan "
          "(`python -m scanner.run`, not `--tickers`); turn it on in Settings if it is off.")
    st.stop()


def f(v, dec=1, suffix=""):
    return "–" if v is None or (isinstance(v, float) and math.isnan(v)) else f"{v:,.{dec}f}{suffix}"


STATUS = {"today": "● entry today", "opens": "opens", "late": "late (window passed)", "passed": "passed"}

tab_pre, tab_hv = st.tabs(["Pre-earnings straddle", "HV − IV timing"])

# ---------------------------------------------------------------- Gao, Xing & Zhang
with tab_pre:
    st.markdown(f"**{timing.GXZ}**: buy an at-the-money straddle at the close 3 sessions before the report and sell "
                "it at the last close before the news. The study found these earned 3.34% on average, more for "
                "smaller, more volatile, fatter-tailed names with more erratic past surprises and lower volume.")
    meta = tm.get("pre_meta") or {}
    fun = [(x["gate"], x["left"]) for x in meta.get("funnel", [])]
    if fun:
        st.html(funnel_html(fun))
    rows = [x for x in tm.get("pre", []) if x.get("eligible")]
    if not rows:
        empty("No upcoming report passes the gates right now. That is a normal result.")
    else:
        if not meta.get("reliable"):
            note(f"Only {meta.get('pool', 0)} names in the pool: quintiles need about 25 to mean much.")
        show_all = st.toggle("Show every quintile", False, help="Off: only Q1, the most favorable fifth by the "
                             "study's characteristics.")
        rows = sorted(rows, key=lambda x: -(x.get("score") or 0))
        if not show_all:
            rows = [x for x in rows if x.get("quintile") == "Q1"] or rows[:5]
        tbl = []
        for x in rows:
            c, st_q, ft = x.get("carry") or {}, x.get("straddle") or {}, x.get("features") or {}
            tbl.append({
                "Ticker": x["ticker"], "Quintile": x.get("quintile"), "Score": x.get("score"),
                "Report": f"{x['report_date']} {x.get('session') or ''}", "Entry close": x.get("entry_date"),
                "Exit close": x.get("exit_date"), "Status": STATUS.get(x.get("status"), x.get("status")),
                "Straddle": f"{x.get('strike', 0):g} exp {x.get('expiry')}",
                "Cost $": (st_q.get("mid") or float("nan")) * 100, "Spread %": st_q.get("spread_pct"),
                "Implied move %": c.get("now_move_pct"), "Break-even move %": c.get("need_move_pct"),
                "If unchanged $": c.get("carry"),
                "Market cap $B": (x.get("market_cap") or float("nan")) / 1e9,
                "Vol 1y %": ft.get("hv252"), "Kurtosis": ft.get("kurt"), "Surprise sd": ft.get("surprise_sd"),
                "$ volume 20d $M": (x.get("dvol") or float("nan")) / 1e6, "Implied ÷ past": ft.get("imp_hist"),
            })
        st.dataframe(pd.DataFrame(tbl), hide_index=True, column_config={
            "Score": st.column_config.ProgressColumn(min_value=0, max_value=1, format="%.2f",
                                                     help="Equal-weight percentile of the six characteristics, in "
                                                          "the study's direction."),
            "Cost $": st.column_config.NumberColumn(format="$%.0f", help="Straddle mid × 100 now."),
            "Spread %": st.column_config.NumberColumn(format="%.1f", help="Straddle bid-ask as % of premium. "
                                                      "The edge is largest in thin names, so slippage matters most."),
            "Implied move %": st.column_config.NumberColumn(format="%.2f", help="Earnings move priced in now "
                                                            "(term-structure isolation)."),
            "Break-even move %": st.column_config.NumberColumn(format="%.2f", help="Priced-in move needed at the exit "
                                                               "close to cover time decay, the spread both ways and "
                                                               "commissions, stock unchanged."),
            "If unchanged $": st.column_config.NumberColumn(format="$%.0f", help="P&L per straddle at the exit close "
                                                            "if the stock and the priced-in move stay where they are. "
                                                            "Usually negative: the study's edge is the priced-in move "
                                                            "rising into the report."),
            "Market cap $B": st.column_config.NumberColumn(format="%.1f"),
            "Vol 1y %": st.column_config.NumberColumn(format="%.0f"),
            "Kurtosis": st.column_config.NumberColumn(format="%.1f", help="Excess kurtosis of daily returns, 1 year."),
            "Surprise sd": st.column_config.NumberColumn(format="%.1f", help="Std of the last 12 EPS surprises, %."),
            "$ volume 20d $M": st.column_config.NumberColumn(format="%.0f"),
            "Implied ÷ past": st.column_config.NumberColumn(format="%.2f", help="Implied move ÷ the stock's average "
                                                            "past earnings move. Lower = cheaper."),
        })
        st.caption("Structure: long ATM straddle, a debit with defined risk (the most you can lose is what you pay). "
                   "It is closed before the news, so it never holds through the report or the IV crush.")
    lg = timing.load_log(data.data_dir() / "pre_straddle_log.csv")
    done = lg.dropna(subset=["ret_fill"]) if len(lg) else lg
    with st.expander(f"Forward test with real quotes ({len(done)} closed, {len(lg) - len(done)} open)"):
        st.caption("Live 3 PM scans record the straddle quote on each entry day and the same contract on the exit "
                   "day. These are real quotes, not a replay.")
        if len(done):
            r = done["ret_fill"].astype(float)
            st.html('<div class="ee-hero">' + "".join([
                stat("Closed", str(len(done)), "Entry and exit both recorded."),
                stat("Avg return at fill", f"{r.mean() * 100:+.1f}%", "Paying mid + half the half-spread each way."),
                stat("Won", f"{(r > 0).sum()}/{len(r)}", "Exit above entry at the assumed fill."),
            ]) + "</div>")
            st.dataframe(done[["ticker", "report_date", "entry_date", "exit_date", "entry_mid", "exit_mid", "ret_fill",
                               "quintile"]], hide_index=True)
        else:
            st.caption("Nothing closed yet.")
    with st.expander("Method and caveats"):
        st.markdown(f"""
- **Source**: {timing.GXZ}, abstract. The full paper is paywalled; our reading is that the exit is the last close
  before the news (report-day close for after-close reports, the day before for before-open reports).
- **Gates**: price, entry window not passed, two-sided straddle quote, spread ≤ {s.pre_max_spread_pct:g}% of premium,
  at least {s.pre_min_features} of 6 characteristics available. Counts above show what each removed.
- **Score**: equal weights, percentile within this scan's eligible names. Directions follow the abstract: smaller
  market cap, higher 1-year volatility, higher kurtosis, more volatile EPS surprises, lower dollar volume. The sixth,
  implied ÷ past earnings move (lower better), comes from a summary of the paper, not the abstract.
- **If unchanged / break-even** use the same Black-Scholes and event-variance split as the rest of the app.
- Lu (2026, SSRN 6710818) reports that from 2020 to 2025 short-volatility structures beat unscreened long-volatility
  ones, and that IV and spread filters mattered for long-volatility trades. Regimes change; size accordingly.
""")

# ---------------------------------------------------------------- Chung & Louis
with tab_hv:
    st.markdown(f"**{timing.CL}**: straddles bought just before earnings earned positive returns, and those bought "
                "just after did worse than usual. The best version paired names where historical volatility sat far "
                "above implied (before the report) against names where implied sat far above historical (after).")
    note("Conflicting evidence: Gao, Xing & Zhang (2018) and a 2023 study of weekly options found no link between "
         "straddle returns and HV − IV. Treat this as a tag to look closer, not a signal.")
    hm = tm.get("hv_iv_meta") or {}
    rows = [x for x in tm.get("pre", []) + tm.get("post", []) if x.get("hv_iv_q")]
    if not rows:
        empty("No names with both a 1-year HV and a 30-day IV in this scan.")
    else:
        if not hm.get("reliable"):
            note(f"Only {hm.get('pool', 0)} names in the pool: quintiles need about 25 to mean much.")
        only = st.toggle("Only flagged names", True, help="BEFORE + Q1 (HV far above IV: cheap vol) and "
                         "AFTER + Q5 (IV far above HV: rich vol).")
        if only:
            rows = [x for x in rows if x.get("flag")]
        tbl = [{"Ticker": x["ticker"], "When": x["timing"],
                "Sessions": x.get("sessions"), "Report": x["report_date"], "HV 1y %": (x.get("hv252") or 0) * 100,
                "IV 30d %": (x.get("iv30") or 0) * 100, "HV − IV pts": x.get("hv_iv"), "Quintile": x["hv_iv_q"],
                "Flag": x.get("flag") or "",
                "Idea": ("long ATM straddle (debit, defined risk)" if x.get("flag") == "cheap pre-earnings vol"
                         else "iron butterfly ~30 days (defined risk; never a naked short straddle)"
                         if x.get("flag") else "")}
               for x in sorted(rows, key=lambda x: (x["timing"], -(x.get("hv_iv") or 0)))]
        if tbl:
            st.dataframe(pd.DataFrame(tbl), hide_index=True, column_config={
                "Sessions": st.column_config.NumberColumn(help="Sessions to the report (BEFORE) or since it (AFTER, "
                                                          "negative)."),
                "HV 1y %": st.column_config.NumberColumn(format="%.0f"),
                "IV 30d %": st.column_config.NumberColumn(format="%.0f", help="30-day ATM IV from bid/ask mids."),
                "HV − IV pts": st.column_config.NumberColumn(format="%+.1f"),
                "Quintile": st.column_config.TextColumn(help="Q1 = HV furthest above IV in this scan's pool."),
            })
        else:
            empty("No name is flagged in this scan.")
        st.caption(f"Windows: BEFORE = reports 3 to {3 + s.timing_window_days} sessions ahead; AFTER = reported in "
                   f"the last {s.timing_window_days} sessions. The study held about a month. HV is 1-year realized; "
                   "the study's exact lookback was not available to us.")

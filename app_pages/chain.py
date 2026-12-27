"""Options Chain: port of the chain viewer notebook. Snapshot chain first; live chain on request."""
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from core import chain as ch
from core import trading_calendar as tc
from ui import charts, data, live
from ui.theme import PLOT, empty, esc, money, note, num, pct, plot_layout, stat

snap, _ = data.load_snapshot()
s = data.settings()
st.title("Options Chain")

known = sorted((snap or {}).get("tickers", {}).keys())
c1, c2 = st.columns([2, 1], vertical_alignment="bottom")
with c1:
    tkr = st.text_input("Ticker", value=st.session_state.get("dd_ticker") or (known[0] if known else ""),
                        placeholder="e.g. AAPL").strip().upper()
with c2:
    go_live = st.button("Load live chain", width="stretch", disabled=not tkr,
                        help="Live request for this ticker's expiries and quotes (cached 5 minutes).")
if not tkr:
    empty("Type a ticker.")
    st.stop()
if go_live:
    st.session_state.setdefault("chain_live", set()).add(tkr)
use_live = tkr in st.session_state.get("chain_live", set())

calls = puts = spot = None
expiry, source, exps = None, "", []
if use_live:
    with st.spinner("Fetching expiries…"):
        exps, err = live.expirations(tkr)
    if err or not exps:
        note(f"Live chain unavailable: {err or 'no listed options'}.")
        use_live = False
    else:
        expiry = st.selectbox("Expiry", exps, index=0)
        with st.spinner("Fetching chain…"):
            calls, puts, spot, err = live.chain(tkr, expiry)
        if err:
            note(f"Live chain unavailable: {err}.")
            use_live = False
        else:
            source = f"live, {live.stamp()}"
if not use_live:
    r = (snap or {}).get("tickers", {}).get(tkr) or {}
    c = r.get("chain1")
    if c and c.get("calls"):
        calls, puts, spot, expiry = pd.DataFrame(c["calls"]), pd.DataFrame(c["puts"]), r.get("spot"), c["expiry"]
        source = (f"snapshot {data.fmt_time(snap['meta'].get('created'))} ({data.age_text(snap['meta'].get('created'))}),"
                  f" strikes within ±20% of spot")
    else:
        empty(f"No chain for {tkr} in the snapshot. Press Load live chain.")
        st.stop()

T = max(tc.year_fraction(tc.today_et(), expiry), 1 / 365)
calls_t = ch.tidy(calls, spot, T, s.risk_free, "C")
puts_t = ch.tidy(puts, spot, T, s.risk_free, "P")
sm = ch.straddle_move(calls_t, puts_t, spot)
pc = ch.put_call(calls_t, puts_t)
mp = ch.max_pain(calls_t, puts_t)
days = (pd.Timestamp(expiry) - tc.today_et()).days

st.caption(f"Source: {source}. IV is ours, from the bid/ask mid with Black-Scholes; rows without both a bid and "
           "an ask are marked stale and their IV uses the last trade.")
st.html('<div class="ee-hero">' + "".join([
    stat("Spot", money(spot, dec=2), "Underlying price used for moneyness and IV."),
    stat("Expiry", f"{esc(expiry)} ({days}d)", "Calendar days to expiry."),
    stat("Straddle move", f"±{num(sm[2], 1)}%" if sm else "–",
         f"ATM {sm[0]:g} straddle {money(sm[1], dec=2)} ÷ spot. Not isolated from base volatility." if sm else "No common strikes."),
    stat("Max pain", money(mp, dec=2) if mp else "–", "Strike where option holders' total expiry payout is smallest. A curiosity, not a forecast."),
    stat("Put/call volume", num(pc["pc_volume"]), f"{pc['put_volume']:,} puts vs {pc['call_volume']:,} calls traded."),
    stat("Put/call OI", num(pc["pc_oi"]), f"{pc['put_oi']:,} vs {pc['call_oi']:,} open interest."),
]) + "</div>")

with st.expander("Filters", expanded=False):
    f1, f2, f3, f4 = st.columns(4)
    rng = f1.slider("Strike range ± %", 2, 50, int(s.chain_range_pct))
    min_oi = f2.number_input("Min open interest", 0, 100000, int(s.chain_min_oi), 10)
    min_vol = f3.number_input("Min volume", 0, 100000, int(s.chain_min_vol), 10)
    sort = f4.selectbox("Sort by", list(ch.SORT_KEYS), index=list(ch.SORT_KEYS).index(s.chain_sort)
                        if s.chain_sort in ch.SORT_KEYS else 0)
    data.update_settings(chain_range_pct=rng, chain_min_oi=min_oi, chain_min_vol=min_vol, chain_sort=sort)

COLS = ["strike", "bid", "ask", "mid", "spread%", "IV%", "volume", "openInterest", "moneyness%", "stale"]
CFG = {"spread%": st.column_config.NumberColumn("Spread %", format="%.1f"),
       "IV%": st.column_config.NumberColumn("IV % (ours)", format="%.1f"),
       "moneyness%": st.column_config.NumberColumn("Money %", format="%+.1f"),
       "openInterest": st.column_config.NumberColumn("OI"),
       "mid": st.column_config.NumberColumn(format="%.2f"),
       "stale": st.column_config.CheckboxColumn("Stale", help="No two-sided quote: mid falls back to the last trade.")}
t1, t2, t3 = st.tabs(["Calls", "Puts", "Volume by strike"])
for tab, df in ((t1, calls_t), (t2, puts_t)):
    with tab:
        view = ch.filter_chain(df, spot, rng, min_oi, min_vol, sort)
        st.caption(f"{len(view)} of {len(df)} contracts shown · {int(view['stale'].sum())} stale")
        st.dataframe(view[[c for c in COLS if c in view]], hide_index=True, height=440, column_config=CFG)
with t3:
    flow = ch.build_flow([(expiry, calls, puts)], spot)
    vb = ch.volume_by_strike(flow, spot, rng)
    if len(vb):
        fig = go.Figure()
        fig.add_bar(x=vb.index, y=vb["call"], name="Call volume", marker_color=PLOT["good"])
        fig.add_bar(x=vb.index, y=-vb["put"], name="Put volume (shown below zero)",
                    marker=dict(color=PLOT["bad"], pattern=dict(shape="/")))
        fig.add_vline(x=spot, line=dict(color=PLOT["grey"], dash="dash"), annotation_text="spot")
        fig.update_layout(barmode="relative", title=dict(text=f"Volume by strike, {expiry}", font=dict(size=13)))
        charts.show(plot_layout(fig, 340), key="vbs")
    else:
        empty("No volume.")

# ---------------------------------------------------------------- unusual activity (live only, several expiries)
st.subheader("Unusual activity and options-flow lean")
if not use_live:
    st.caption("Needs the live chain across several expiries. Press Load live chain above.")
else:
    n = int(s.activity_expiries)
    with st.spinner(f"Scanning the next {n} expiries…"):
        got = []
        for e in exps[:n]:
            c_, p_, sp_, err = live.chain(tkr, e)
            if not err:
                got.append((e, c_, p_))
    if not got:
        note("No expiries could be loaded for the activity scan.")
    else:
        flow = ch.build_flow(got, spot)
        fl = ch.flow_lean(flow)
        un = ch.unusual(flow, s.activity_min_volume, s.activity_vol_oi, s.activity_min_premium)
        st.html('<div class="ee-hero">' + "".join([
            stat("Flow lean", esc(fl["lean"]), "From out-of-the-money premium: 60%+ in calls bullish, 40% or less bearish."),
            stat("OTM call share", pct(fl.get("otm_call_share"), 0), "Share of OTM premium in calls (directional bets)."),
            stat("All call share", pct(fl.get("call_share"), 0), "Share of all premium in calls."),
            stat("Call premium", money(fl.get("call_premium")), "Volume × mid × 100, all calls."),
            stat("Put premium", money(fl.get("put_premium")), "Volume × mid × 100, all puts."),
        ]) + "</div>")
        st.caption(f"Unusual = volume ≥ {s.activity_min_volume}, volume/OI ≥ {s.activity_vol_oi:g} (new money) and "
                   f"premium ≥ ${s.activity_min_premium:,.0f}, across {len(got)} expiries. Last trade near the ask "
                   "suggests buyers; near the bid, sellers. Both are guesses from one print.")
        if len(un):
            show = un.head(int(s.activity_top_n))[["expiry", "type", "strike", "money", "volume", "openInterest",
                                                  "vol/OI", "premium$", "last trade"]]
            st.dataframe(show, hide_index=True, column_config={
                "premium$": st.column_config.NumberColumn("Premium", format="$%.0f"),
                "vol/OI": st.column_config.NumberColumn(format="%.1f"),
                "openInterest": st.column_config.NumberColumn("OI")})
        else:
            empty("Nothing unusual by these rules.")

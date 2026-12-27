"""Ticker Deep Dive: everything behind one name's numbers."""
import pandas as pd
import streamlit as st

from core.cases import cases
from core.payoff import payoff_curves
from ui import charts, data
from ui.cards import prob_bar
from ui.theme import (bad, chip, empty, esc, kv, money, note, num, pct, signed_class, stat, tier_chip)

snap, msg = data.load_snapshot()
s = data.settings()

st.title("Ticker Deep Dive")
known = sorted((snap or {}).get("tickers", {}).keys())
default = st.session_state.get("dd_ticker") or st.query_params.get("ticker")
c1, c2, c3 = st.columns([2, 2, 1.2], vertical_alignment="bottom")
with c1:
    pick = st.selectbox("Ticker from the snapshot", known, index=known.index(default) if default in known else None,
                        placeholder="Choose a scanned name")
with c2:
    typed = st.text_input("…or any ticker", placeholder="e.g. AAPL", help="Names outside the snapshot need a live "
                          "request (button on the right).").strip().upper()
ticker = typed or pick
with c3:
    refresh = st.button("Refresh this ticker" if ticker in known else "Analyze live", width="stretch",
                        disabled=not ticker, help="Makes a live data request for this one name. Results stay in your "
                        "browser session; the snapshot on disk is not changed.")
if not ticker:
    if snap is None:
        empty(f"No snapshot yet. {msg} Type a ticker and press Analyze live, or run the scanner.")
    else:
        empty("Pick a ticker to see its implied vs historical move, model fit, every structure and the bull/bear case.")
    st.stop()
st.session_state["dd_ticker"] = ticker
st.query_params["ticker"] = ticker

if refresh:
    with st.spinner(f"Fetching {ticker}…"):
        ok, m = data.refresh_ticker(ticker, snap)
    (st.success if ok else st.warning)(m + ("" if ok or snap is None else f" Snapshot is {data.age_text(snap['meta'].get('created'))}."))

r = data.ticker_result(snap, ticker)
live = data.is_live(ticker)
if r is None:
    empty(f"{ticker} is not in the latest snapshot. Press Analyze live to fetch it.")
    st.stop()

rep = r.get("report") or {}
src = f"live, {data.fmt_time(live['at'])}" if live else \
    f"snapshot {data.fmt_time(snap['meta'].get('created'))} ({data.age_text(snap['meta'].get('created'))})"
st.html(f"""<div class="ee-head" style="justify-content:flex-start;gap:14px">
<span class="ee-tkr" style="font-size:2rem">{esc(ticker)}</span>
<span style="color:var(--ee-muted)">{esc(r.get('company') or '')}</span>{tier_chip(r.get('tier')) if r.get('tier') else ''}
{chip('live' if live else 'snapshot', src)}</div>
<div class="ee-sub">Reports {esc(rep.get('report_date', '?'))} {esc(rep.get('assumed_session') or '')}
{'(confirmed)' if rep.get('confirmed') else '(not confirmed)'} · reaction session {esc(rep.get('reaction_date', '?'))}
· enter by {esc(data.fmt_time(r.get('enter_by')))} · price {money(r.get('spot') or r.get('price_close'), dec=2)} · data: {esc(src)}</div>""")
for f in rep.get("flags") or []:
    note(f)
if r.get("error"):
    note(f"Analysis stopped early: {r['error']}. Showing what was available.")
for p in r.get("problems") or []:
    st.caption(f"⚠ {p}")

ev = r.get("event") or {}
m = r.get("model") or {}
summ = r.get("summary") or {}
implied = r.get("implied_abs_pct")
st.html('<div class="ee-hero">' + "".join([
    stat("Implied move", f"±{num(implied, 1)}%", f"Event part of the options' price, isolated from base volatility. Method: {ev.get('method') or '–'}."),
    stat("Raw straddle", f"±{num(r.get('straddle_pct'), 1)}%", "ATM straddle ÷ price, before removing base volatility. Shown for comparison only."),
    stat("Model expected", f"±{num(r.get('expected_abs_pct'), 1)}%", "Average absolute move from the weighted model blend (20,000 simulations)."),
    stat("Same-quarter avg", f"±{num(summ.get('sameq_avg_abs'), 1)}%", f"Plain average of {summ.get('sameq_n', 0)} same-quarter reactions."),
    stat("Implied ÷ expected", f"{num(r.get('ratio'))} {esc(r.get('ratio_label') or '')}",
         f"Below {s.cheap_ratio:g} cheap, above {s.rich_ratio:g} rich. Same-quarter version: {num(r.get('ratio_sameq'))} ({r.get('ratio_sameq_label')})."),
    stat("P(move beats implied)", pct(r.get("p_exceed"), 0, frac=True), "Model chance the reaction is bigger than the implied move."),
    stat("Past moves", str(r.get("n_moves") or 0), "Reactions found in the lookback window. Under 8: no model."),
]) + "</div>")
if r.get("ratios_disagree"):
    note(f"The model and the plain same-quarter average disagree ({r.get('ratio_label')} vs {r.get('ratio_sameq_label')}).")
st.caption(f"Event method: **{ev.get('method') or 'n/a'}**. Base vol {pct(ev.get('base_vol'), 1, frac=True)}; "
           f"unisolated move {pct(ev.get('unisolated_move'), 1, frac=True)}. "
           f"Report-time methods: " + ", ".join(f"{k} {v}" for k, v in (summ.get("methods") or {}).items()))

tabs = st.tabs(["Moves & model", "Trades", "Run-up & direction", "Fundamentals", "Bull / bear"])

# ---------------------------------------------------------------- moves and model
with tabs[0]:
    hist = r.get("history") or []
    if hist:
        charts.show(charts.reactions(hist), key="reactions")
    else:
        empty("No past reactions found.")
    if m.get("status") == "ok":
        a, b = st.columns([3, 2])
        with a:
            charts.show(charts.model_fit(m, implied, [h["move"] for h in hist]), key="modelfit")
        with b:
            st.markdown(f"**Models ranked by {m.get('criterion')}** (weights = exp(−Δ/2), normalized)")
            tbl = pd.DataFrame([{"Model": t["model"], m.get("criterion"): t.get(m.get("criterion")),
                                 "Δ": t["delta"], "Weight": t["weight"]} for t in m.get("table") or []])
            st.dataframe(tbl, hide_index=True, column_config={
                "Weight": st.column_config.ProgressColumn(format="%.2f", min_value=0, max_value=1),
                "Δ": st.column_config.NumberColumn(format="%.2f"),
                m.get("criterion"): st.column_config.NumberColumn(format="%.1f")})
            sea = m.get("seasonal") or {}
            if sea.get("run"):
                st.caption(f"Seasonal test: {sea.get('reason')} (scale ×{num(sea.get('scale'))}).")
            st.caption(f"P(up) from past moves: {pct(m.get('p_up'), 0, frac=True)}.")
    else:
        empty(f"Not enough history for a model ({r.get('n_moves') or 0} past moves; need {s.min_moves}).")

# ---------------------------------------------------------------- trades
with tabs[1]:
    trades = r.get("trades") or []
    if not trades:
        empty("No structures priced (no usable chain, model or IV).")
    q = r.get("dividend_yield") or 0.0
    for i, t in enumerate(sorted(trades, key=lambda x: -(x.get("ev_per_risk") or -9))):
        credit = t["net_fill"] < 0
        head = (f"{t['structure']} ({t['mode']}): EV {money(t['ev_fill'], True)} / max loss {money(t['max_loss'])}"
                + ("  ⚠ stale leg" if t.get("stale") else ""))
        with st.expander(head, expanded=i == 0):
            a, b = st.columns([2, 3])
            with a:
                st.html('<div class="ee-kv">' + "".join([
                    kv("Credit" if credit else "Debit", money(abs(t["net_fill"])), f"At your fill. Mid {money(abs(t['net_mid']))}, natural {money(abs(t['net_natural']))}."),
                    kv("Max loss", money(t["max_loss"]), "At expiry, at your fill, with commissions both ways."),
                    kv("Max profit", money(t["max_profit"]), "At expiry, at your fill, with commissions."),
                    kv("EV at fill", money(t["ev_fill"], True), "Next close after the crush, 20k sims, after costs.", signed_class(t["ev_fill"])),
                    kv("EV at mid", money(t["ev_mid"], True), "Same, if you filled at the mid (optimistic).", signed_class(t["ev_mid"])),
                    kv("EV range", f"{money(t.get('ev_lo'), True)} to {money(t.get('ev_hi'), True)}", "5th-95th percentile over 200 bootstrap resamples."),
                    kv("P(profit)", pct(t["p_profit"], 0, frac=True), "At the next close after the crush."),
                    kv("5th pct P&L", money(t.get("p5"), True), "A bad-but-plausible outcome.", signed_class(t.get("p5"))),
                    kv("EV at expiry", money(t.get("ev_expiry"), True), "If held to expiry instead.", signed_class(t.get("ev_expiry"))),
                ]) + "</div>")
                be = ", ".join(f"{money(b_, dec=2)} ({pct(p_, 1, True)})" for b_, p_ in zip(t.get("breakevens") or [], t.get("breakevens_pct") or []))
                st.caption(f"Legs `{t['legs']}` · breakevens {be or '–'} · commissions {money(t.get('commissions'), dec=2)}")
                if t.get("replay_n"):
                    st.caption(f"Past wins {t['replay_wins']}/{t['replay_n']}: today's trade replayed on past moves. "
                               "A replay, not a backtest (past option prices are not available).")
                legs = pd.DataFrame(t.get("legs_detail") or [])
                if len(legs):
                    legs["iv"] = legs["iv"] * 100
                    st.dataframe(legs.rename(columns={"qty": "Qty", "kind": "Type", "strike": "Strike", "bid": "Bid",
                                                      "ask": "Ask", "mid": "Mid", "stale": "Stale", "iv": "IV %", "oi": "OI"}),
                                 hide_index=True, column_config={"IV %": st.column_config.NumberColumn(format="%.1f")})
            with b:
                curves = payoff_curves(t, r["spot"], r["T1"], r.get("time_left") or 0, ev.get("event_var") or 0,
                                       r.get("risk_free") or s.risk_free, q, s.fill_share, s.commission, implied)
                if curves:
                    charts.show(charts.payoff(curves, implied, t.get("replay_moves") or [], t.get("replay_pnl") or [],
                                                  t.get("breakevens_pct"), f"{t['structure']} P&L per contract"), key=f"payoff_{i}")
            if t["mode"] in ("IV Crush", "Big Move", "Directional") and r.get("T1"):
                from ui.plan_view import render_action_plan, take_trade_form
                ap = render_action_plan(t, r, s, key=f"plan_{i}")
                take_trade_form(t, r, s, ap, key=f"take_{i}")

# ---------------------------------------------------------------- run-up and direction
with tabs[2]:
    a, b = st.columns(2)
    with a:
        if r.get("runup"):
            charts.show(charts.runup(r["runup"]), key="runup")
    with b:
        st.markdown("**Direction model: up / down / flat**")
        d = r.get("direction") or {}
        rep_ = (snap or {}).get("meta", {}).get("direction_report") or {}
        if d.get("status") == "ok":
            st.html(prob_bar(d["p_down"], d["p_flat"], d["p_up"], d.get("band_pct")))
            if not d.get("passes"):
                note("Display only. In walk-forward testing (each year scored by a model trained on earlier years) this "
                     f"model did not beat simply using past class frequencies: skill {num(rep_.get('skill_pct') or d.get('skill_pct'), 1)}%, "
                     f"AUC up-vs-down {num(rep_.get('auc_up_vs_down'), 3)}. Treat these numbers as noise.")
            st.caption(f"Flat = within ±{num(d.get('band_pct'), 1)}% (half this stock's average past move). "
                       f"Trained {str(d.get('trained_at') or '')[:10]}.")
        else:
            empty(f"Direction model: {d.get('status', 'not available')}.")

# ---------------------------------------------------------------- fundamentals
fund = r.get("fundamentals") or {}
peers = fund.get("peers") or {}
with tabs[3]:
    if not fund:
        empty("No fundamentals in this snapshot for this name. Re-run the scanner or press Refresh.")
    else:
        for e in fund.get("errors") or []:
            st.caption(f"⚠ {e}")
        a, b = st.columns(2)
        with a:
            st.markdown("**EPS estimates**")
            if fund.get("eps_estimates"):
                st.dataframe(pd.DataFrame(fund["eps_estimates"]), hide_index=True)
            st.markdown("**Revenue estimates**")
            if fund.get("revenue_estimates"):
                rev = pd.DataFrame(fund["revenue_estimates"])
                for c in ("avg", "low", "high", "yearAgoRevenue"):
                    if c in rev:
                        rev[c] = rev[c] / 1e9
                st.dataframe(rev, hide_index=True, column_config={c: st.column_config.NumberColumn(c + " ($B)", format="%.2f")
                                                                 for c in ("avg", "low", "high", "yearAgoRevenue")})
        with b:
            st.markdown("**Beat / miss history**")
            eh = pd.DataFrame(r.get("eps_history") or [])
            if len(eh):
                eh["result"] = eh["surprise_pct"].map(lambda v: "▲ beat" if v and v > 0 else "▼ miss" if v and v < 0 else "• in line")
                st.dataframe(eh.iloc[::-1].head(12), hide_index=True)
            st.markdown("**P/E vs sector peers** (S&P 500)")
            if peers.get("status") == "ok":
                st.html('<div class="ee-hero">' + "".join([
                    stat("Trailing P/E", num(peers.get("pe"), 1), "From Yahoo quote summary."),
                    stat(f"{peers['sector']} median", num(peers.get("sector_median_pe"), 1), f"{peers['n_sector']} peers with a positive P/E."),
                    stat("vs median", pct(peers.get("pe_vs_median_pct"), 0, True), "Above zero = pricier than the median peer."),
                    stat("Forward P/E", f"{num(peers.get('fwd_pe'), 1)} vs {num(peers.get('sector_median_fwd_pe'), 1)}", "Ticker vs sector median, forward earnings."),
                ]) + "</div>")
                st.dataframe(pd.DataFrame(peers.get("peers") or []), hide_index=True,
                             column_config={"market_cap": st.column_config.NumberColumn("Market cap", format="compact")})
            else:
                st.caption(f"Peer comparison unavailable: {peers.get('status', 'no data')}.")

# ---------------------------------------------------------------- bull / bear
with tabs[4]:
    cs = cases(r, fund, peers)
    a, b = st.columns(2)
    with a:
        st.markdown("#### ▲ Bull case")
        st.html("<ul class='ee-list'>" + "".join(f"<li>{esc(x)}</li>" for x in cs["bull"]) + "</ul>" if cs["bull"]
                else "<p>No bull-side rule triggered.</p>")
    with b:
        st.markdown("#### ▼ Bear case")
        st.html("<ul class='ee-list'>" + "".join(f"<li>{esc(x)}</li>" for x in cs["bear"]) + "</ul>" if cs["bear"]
                else "<p>No bear-side rule triggered.</p>")
    st.caption(cs["note"])
    p = r.get("paper") or {}
    if p.get("trade"):
        st.divider()
        st.markdown("**Paper screener view** (heuristic, not fitted)")
        st.caption(f"Quintile {p.get('quintile', '-')} · score {num(p.get('score'))} · iron butterfly on {p.get('front')} "
                   f"closed {p.get('exit_date')}: EV {money(p['trade']['ev_fill'], True)}, max loss {money(p['trade']['max_loss'])}.")

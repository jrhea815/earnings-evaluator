"""My Trades: trades you took, marked to market, with a game plan that updates on every mark."""
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from core import positions as pz
from core import trading_calendar as tc
from ui import charts, data
from ui.theme import PLOT, chip, empty, esc, kv, money, note, plot_layout, signed_class, stat

st.title("My Trades")
st.caption("Your own record of trades placed at your broker. This app never places orders. Marks come from the "
           "scanner (twice a day) or the Refresh button, valued at your fill to close, after commissions.")
s = data.settings()
store = data.positions_store()
writable, why = data.can_write()
ps = store.load()
open_ = [p for p in ps if p.get("status") == pz.OPEN]
closed = [p for p in ps if p.get("status") == pz.CLOSED]
now = pd.Timestamp.now(tz=tc.ET)

unreal = sum((pz.last_mark(p) or {}).get("pnl_total") or 0 for p in open_)
realized = sum(p.get("realized") or 0 for p in closed)
risk = sum((p.get("max_loss") or 0) * p["contracts"] for p in open_)
st.html('<div class="ee-hero">' + "".join([
    stat("Open trades", str(len(open_)), "Positions you recorded and have not closed."),
    stat("Unrealized P&L", money(unreal, True), "Sum of the latest marks, at your fill to close.", signed_class(unreal)),
    stat("Max loss at risk", money(risk), "Sum of defined max losses for open trades at your entry prices."),
    stat("Closed trades", str(len(closed)), "Settled with the price you recorded."),
    stat("Realized P&L", money(realized, True), "After commissions both ways.", signed_class(realized)),
]) + "</div>")
if not writable:
    note(why)

if open_ and writable and st.button("Refresh marks (live quotes)", icon=":material/refresh:"):
    from providers import get_provider
    provider = get_provider(data._secrets())
    with st.spinner("Pricing open trades…"):
        fresh = []
        for p in ps:
            if p.get("status") == pz.OPEN:
                p = pz.add_mark(p, pz.mark(p, provider, now, s.fill_share, s.commission))
            fresh.append(p)
        store.save(fresh)
    st.rerun()

if not ps:
    empty("No trades yet. Open a ticker in Deep Dive, expand a structure and use Take this trade.")
    st.stop()

ALERT_TIP = {"target reached": "Your profit target is met.", "loss limit reached": "Your loss limit is hit.",
             "time stop passed": "The reaction close has passed; the plan's exit time.", "expired": "Past expiry."}

for p in sorted(open_, key=lambda x: x.get("reaction_date") or ""):
    gp = pz.game_plan(p, now)
    m = gp["mark"] or {}
    alerts = "".join(chip(f"⚑ {a}", ALERT_TIP.get(a, ""), "bad") for a in gp["alerts"])
    pnl = m.get("pnl_total")
    st.html(f"""<div class="ee-card {'crush' if p['mode'] == 'IV Crush' else 'move'}">
  <div class="ee-head"><span class="ee-tkr">{esc(p['ticker'])}</span><span>{chip(gp['phase'], 'Where the trade is in its life')}{alerts}</span></div>
  <div class="ee-sub">{esc(p['structure'])} <code>{esc(p['legs_text'])}</code> exp {esc(p.get('expiry'))} ·
    {p['contracts']} contract(s) · opened {esc(data.fmt_time(p['opened_at']))}</div>
  <div class="ee-kv">
    {kv('Entry / contract', money(abs(p['entry_net'])) + (' cr' if p['entry_net'] < 0 else ' db'), 'What you recorded. Model fill was ' + money(abs(p.get('model_net_fill') or 0)))}
    {kv('P&L now', money(pnl, True), 'Latest mark × contracts, at your fill to close, after commissions.', signed_class(pnl))}
    {kv('Max loss', money((p.get('max_loss') or 0) * p['contracts']), 'Defined worst case at your entry, all contracts.')}
    {kv('Target', money(p.get('target')) if p.get('target') else '–', 'Your profit target, total.')}
    {kv('Loss limit', money(p.get('loss_limit')) if p.get('loss_limit') else '–', 'Your loss limit, total. Cannot stop a gap.')}
    {kv('Marked', esc(data.fmt_time(m.get('at')) if m else 'never'), 'Method: ' + str(m.get('method', '–')))}
  </div>
  <div class="ee-reason"><b>Game plan:</b> {esc(gp['headline'])}<ul class="ee-list">{''.join(f'<li>{esc(x)}</li>' for x in gp['lines'])}</ul></div>
</div>""")
    marks = [x for x in p.get("marks") or [] if x.get("pnl_total") is not None]
    with st.expander(f"{p['ticker']}: marks, notes and close"):
        if len(marks) >= 2:
            fig = go.Figure(go.Scatter(x=[x["at"] for x in marks], y=[x["pnl_total"] for x in marks], mode="lines+markers",
                                       line=dict(color=PLOT["good"]), name="P&L"))
            fig.add_hline(y=0, line=dict(color=PLOT["grey"], width=1))
            if p.get("target"):
                fig.add_hline(y=p["target"], line=dict(color=PLOT["good"], dash="dot"), annotation_text="target")
            if p.get("loss_limit"):
                fig.add_hline(y=-abs(p["loss_limit"]), line=dict(color=PLOT["bad"], dash="dot"), annotation_text="limit")
            fig.update_layout(title=dict(text="P&L over time", font=dict(size=13)))
            fig.update_yaxes(tickprefix="$")
            charts.show(plot_layout(fig, 260, legend=False), key=f"pnl_{p['id']}")
        if p.get("notes"):
            st.caption(f"Notes: {p['notes']}")
        if marks and marks[-1].get("legs"):
            st.dataframe(pd.DataFrame(marks[-1]["legs"]), hide_index=True)
        if writable:
            with st.form(f"close_{p['id']}"):
                credit = p["entry_net"] < 0
                default = abs((pz.last_mark(p) or {}).get("value_fill") or 0)
                c1, c2 = st.columns(2)
                px = c1.number_input(f"{'Paid to close' if credit else 'Received to close'} per contract ($)",
                                     0.0, 1e6, float(round(default, 2)), 1.0)
                reason = c2.selectbox("Why", ["time stop (reaction close)", "profit target", "loss limit", "expired",
                                              "other"])
                if st.form_submit_button("Close trade"):
                    close_net = -px if credit else px
                    store.update(p["id"], **pz.close_position(p, close_net, now, reason, s.commission))
                    st.rerun()
                sure = st.checkbox("I want to delete this record (cannot be undone)")
                if st.form_submit_button("Delete record") and sure:
                    store.save([x for x in store.load() if x["id"] != p["id"]])
                    st.rerun()

if closed:
    st.subheader("Closed")
    st.dataframe(pd.DataFrame([{"Ticker": p["ticker"], "Structure": p["structure"], "Contracts": p["contracts"],
                                "Opened": p["opened_at"][:10], "Closed": (p.get("closed_at") or "")[:10],
                                "Entry": p["entry_net"], "Exit": p.get("close_net"), "Realized $": p.get("realized"),
                                "Model EV $": (p.get("model_ev_fill") or 0) * p["contracts"], "Why": p.get("close_reason")}
                               for p in closed]), hide_index=True,
                 column_config={"Realized $": st.column_config.NumberColumn(format="$%.0f"),
                                "Model EV $": st.column_config.NumberColumn(format="$%.0f")})

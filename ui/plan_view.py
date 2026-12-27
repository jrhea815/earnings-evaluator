"""Action plan panel and the Take a Trade form, shown under each structure in Deep Dive."""
from __future__ import annotations

import pandas as pd
import streamlit as st

from core import trading_calendar as tc
from core.plan import action_plan
from core.positions import new_position
from ui import data
from ui.theme import esc, money, note, num, pct, stat


def render_action_plan(t: dict, r: dict, s, key: str) -> dict:
    ap = action_plan(t, r, s)
    st.markdown("##### Action plan")
    st.caption("Rules applied to the model's numbers, not advice. Prices are reaction-day closes, after the IV crush, "
               "at your fill with commissions.")
    if ap["levels"]:
        rows = []
        for lv in ap["levels"]:
            lo = f"{money(lv['low_price'], dec=2)} ({pct(lv['low_pct'], 1, True)})" if lv["low_price"] else "–"
            hi = f"{money(lv['high_price'], dec=2)} ({pct(lv['high_pct'], 1, True)})" if lv["high_price"] else "–"
            rows.append({"P&L per contract": money(lv["pnl"], True), "Level": lv["label"],
                         "If the stock": lv["condition"], "Low": lo, "High": hi})
        st.dataframe(pd.DataFrame(rows), hide_index=True)
    sch = pd.DataFrame([{"When": data.fmt_time(x["when"]) if "T" in str(x["when"]) else x["when"], "What": x["what"]}
                        for x in ap["schedule"]])
    a, b = st.columns(2)
    with a:
        st.markdown("**Schedule**")
        st.dataframe(sch, hide_index=True)
        st.markdown("**Exit rules compared** (same 20,000 simulated moves)")
        st.dataframe(pd.DataFrame([{"Rule": x["rule"], "EV": money(x["ev"], True),
                                    "P(profit)": pct(x["p_profit"], 0, frac=True), "Note": x["note"]}
                                   for x in ap["rules"]]), hide_index=True)
    with b:
        tech = ap["technicals"]
        st.markdown("**Chart levels** (context only)")
        if tech.get("status") == "ok":
            st.html('<div class="ee-hero">' + "".join([
                stat("RSI 14", f"{num(tech['rsi14'], 0)} {esc(tech['rsi_label'].split(' ')[0])}",
                     "Wilder RSI on daily closes. 70+ overbought, 30 or less oversold."),
                stat("SMA 20 / 50 / 200", " / ".join(num(tech.get(k), 0) for k in ("sma20", "sma50", "sma200")),
                     "Simple moving averages of daily closes."),
                stat("Support", ", ".join(num(v, 2) for v in tech.get("support") or []) or "–", "Recent swing lows below the price."),
                stat("Resistance", ", ".join(num(v, 2) for v in tech.get("resistance") or []) or "–", "Recent swing highs above the price."),
            ]) + "</div>")
            st.caption(f"Trend: {tech['trend']}.")
            for line in ap["strike_context"]:
                st.markdown(f"- {line}")
            st.caption("Price-trend features did not predict earnings direction in our walk-forward test; use these "
                       "for strike placement, not for calling the move.")
        else:
            st.caption(f"Chart levels unavailable ({tech.get('status', 'not in this snapshot; re-scan')}).")
    note(ap["gap_note"])
    sz = ap["sizing"]
    if sz["portfolio"]:
        st.caption(f"Sizing: {sz['max_contracts']} contract(s) keep max loss within {sz['risk_pct']:g}% of "
                   f"${sz['portfolio']:,.0f}. Set the portfolio size on Settings or the paper tab.")
    return ap


def take_trade_form(t: dict, r: dict, s, ap: dict, key: str) -> None:
    ok, why = data.can_write()
    held = [p for p in data.positions_store().load() if p.get("status") == "open" and p["ticker"] == r["ticker"]]
    with st.popover("Take this trade", icon=":material/add_task:", disabled=t.get("stale", False),
                    help="Record a trade you placed at your broker. This app never places orders."):
        if held:
            st.caption(f"You already track {len(held)} open {r['ticker']} trade(s).")
        if not ok:
            st.warning(why)
            return
        credit = t["net_fill"] < 0
        with st.form(f"take_{key}"):
            st.markdown(f"**{esc(r['ticker'])} {esc(t['structure'])}** `{t['legs']}` exp {r.get('expiry1')}")
            contracts = st.number_input("Contracts", 1, 500, max(1, int(ap["sizing"]["max_contracts"] or 1)))
            fill = st.number_input(f"Your actual {'credit received' if credit else 'debit paid'} per contract ($)",
                                   0.0, 100000.0, float(abs(t["net_fill"])), 1.0,
                                   help=f"Model fill {money(abs(t['net_fill']))}, mid {money(abs(t['net_mid']))}.")
            top = (t.get("max_profit") if t.get("max_profit") not in (None, float("inf")) else abs(t["net_fill"]))
            tgt = st.number_input("Profit target, total $ (0 = none)", 0.0, 1e7, 0.0, 10.0,
                                  help=f"For reference, half the max profit is {money(top / 2 * 1)} per contract.")
            lim = st.number_input("Loss limit, total $ (0 = none)", 0.0, 1e7, 0.0, 10.0,
                                  help="A reminder line on the game plan. It cannot protect against the overnight gap.")
            notes = st.text_area("Notes", placeholder="Why you took it, what would make you exit early…")
            if st.form_submit_button("Save trade", type="primary"):
                now = pd.Timestamp.now(tz=tc.ET)
                entry_net = -fill if credit else fill
                pos = new_position(t, r, contracts, entry_net, now, target=tgt or None, loss_limit=lim or None,
                                   notes=notes, levels=ap.get("levels"))
                data.positions_store().add(pos)
                st.success(f"Saved. Track it on My Trades. Max loss at your entry: {money(pos['max_loss'] * contracts)}.")

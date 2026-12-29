"""Display only: the one page, built from a snapshot. Native Streamlit elements so light and dark themes both work;
every status is said in words (badges carry text), never by color alone."""
from __future__ import annotations

import pandas as pd
import streamlit as st

from config import SIZE_BUCKETS, size_bucket, size_label
from config import CONFIG
from core import explain, freshness, inplay
from core import trading_calendar as tc

SIZE_NAME = {k: name for k, name, *_ in SIZE_BUCKETS}
ANY = "any"


def size_picker() -> str | None:
    """Trade size: the most one trade can lose. None = the best trades of any size."""
    opts = [ANY] + [k for k, *_ in SIZE_BUCKETS]
    pick = st.segmented_control("Trade size: the most one trade can lose", opts, default=ANY, key="size",
                                format_func=lambda k: "Any size" if k == ANY else size_label(k),
                                help="Max loss of one contract set, commissions included. Smaller sizes show each "
                                     "ticker's best trade that fits, which can differ from its best trade overall.")
    return None if pick in (None, ANY) else pick


FOOTER = "Research tool, not financial advice. It never places orders."


def when(t, day: bool = True) -> str:
    t = pd.Timestamp(t).tz_convert(tc.ET)
    clock = t.strftime("%I:%M %p").lstrip("0")
    return f"{t:%a %b} {t.day} {clock}" if day else clock


def usd(x: float, sign: bool = False) -> str:
    s = f"${abs(x):,.0f}"
    return ("+" if x >= 0 else "−") + s if sign else ("−" if x < 0 else "") + s


def usd2(x: float) -> str:
    return f"${abs(x):,.2f}"


def legs_text(c: dict) -> str:
    return " / ".join(f"{'BUY' if l['qty'] > 0 else 'SELL'} {l['strike']:g} {'call' if l['kind'] == 'C' else 'put'}"
                      for l in c["legs"])


def day_text(d) -> str:
    d = pd.Timestamp(d)
    return f"{d:%a %b} {d.day}"


def top_line(snap: dict, now, cfg, n_trades: int, size: str | None) -> None:
    m = snap["meta"]
    created = pd.Timestamp(m["created"])
    of = f" ({SIZE_NAME[size]})" if size else ""
    st.markdown(f"**Scanned {when(created)} ET** · market {'open' if m['market_open'] else 'closed'} · "
                f"**{m['n_scanned']} reports scanned, {n_trades} trade{'s' if n_trades != 1 else ''}{of}**")
    fr = freshness.status(created, now, cfg)
    if fr["stale"]:
        st.error(f"**Stale: don't trade from this.** This scan is from {when(created)}; a scheduled scan was due "
                 f"{when(fr['due'])} ET and hasn't arrived. Check that the PC ran scan.bat.", icon=":material/block:")
    if m.get("indicative"):
        st.warning("**Indicative.** This scan ran while the market was closed, so quotes may be stale. Nothing from it "
                   "was logged.", icon=":material/schedule:")
    probs = m.get("problems") or []
    if probs:
        st.caption("Data problems: " + "; ".join(probs[:3]) + (f" (and {len(probs) - 3} more)" if len(probs) > 3 else ""))


def card(c: dict, i: int | None, key: str, frozen: bool = False) -> None:
    rep, p = c["report"], c["plan"]
    with st.container(border=True):
        head = f"**{i} · {c['ticker']}**" if i else f"**{c['ticker']}**"
        note = f" ({c['note']})" if c.get("note") else ""
        st.markdown(f"{head} &nbsp; {c['structure']}{note} &nbsp;·&nbsp; Reports {day_text(rep['date'])} "
                    f"{rep['session']}")
        badges = []
        if c.get("thin_edge"):
            badges.append(":orange-badge[:material/warning: Thin edge: the EV range reaches zero]")
        if frozen:
            badges.append(f":blue-badge[:material/lock: In play, frozen at the {when(c.get('frozen_at') or c['enter_by'])} "
                          f"scan]")
        if badges:
            st.markdown(" ".join(badges))
        exp = pd.Timestamp(c["expiry"])
        st.markdown(f"`{legs_text(c)}`, exp {exp:%b} {exp.day} &nbsp;·&nbsp; **Enter by {when(c['enter_by'])} ET**")
        pay = (f"Pay **{usd2(c['net_fill'] / 100)}** or less" if c["net_fill"] > 0
               else f"Collect **{usd2(-c['net_fill'] / 100)}** or more")
        size = SIZE_NAME[c.get("size") or size_bucket(c["max_loss"])]
        st.markdown(f"{pay} · Max loss **{usd(c['max_loss'])}** ({size}) · EV **{usd(c['ev'], True)}** "
                    f"({c['ev_per_risk']:.0%} of risk) · Chance of profit **{c['p_profit']:.0%}**")
        st.markdown(f"**WHY** &nbsp; {c['why']}  \n**CHART** &nbsp; {c['chart_text']}")
        with st.expander("What's driving this trade", icon=":material/lightbulb:"):
            st.markdown("\n".join(f"- {d}" for d in explain.drivers(c, CONFIG)))
        if c.get("wide_spreads"):
            st.markdown(":material/info: Wide spreads: use a limit order.")
        st.markdown("**ENTRY PLAN**")
        st.markdown("\n".join(f"- **{k}** &nbsp; {v}" for k, v in explain.entry(c, CONFIG)))
        st.markdown(f"**EXIT PLAN ({day_text(p['reaction_day'])})**")
        st.markdown("\n".join(f"- **{k}** &nbsp; {v}" for k, v in p["lines"]))
        for n in p["notes"]:
            st.caption(n)
        with st.expander("Why these times", icon=":material/schedule:"):
            st.markdown("\n".join(f"- **{k}.** {v}" for k, v in explain.timing(c, CONFIG)))
        st.caption(f"EV range {usd(c['ev_lo'], True)} to {usd(c['ev_hi'], True)} (200 resamples of "
                   f"{c['n_moves']} past moves). Implied move: {c['implied_method']}; raw straddle "
                   f"{c['straddle_pct']:.1f}%. Prices use fills at 50% of the spread, both ways, with commissions.")
        if st.button("Chart", key=f"chart_{key}", icon=":material/candlestick_chart:"):
            chart_dialog(c)


@st.dialog("Chart", width="large")
def chart_dialog(c: dict) -> None:
    from ui.chartfig import figure
    st.markdown(f"**{c['ticker']}** · {c['structure']} · 6 months, daily")
    if not c.get("chart_series"):
        st.info("This snapshot has no chart data for this card. The next scan adds it.")
        return
    st.plotly_chart(figure(c), use_container_width=True, config={"displayModeBar": False})
    st.caption("Lines are labeled on the chart: SMAs, hard levels, breakevens at the reaction close, the profit "
               "target and any stop, all as stock prices.")


def skipped(snap: dict) -> None:
    sk = snap.get("skipped") or []
    with st.expander(f"Why other names were skipped ({len(sk)})"):
        if not sk:
            st.write("No names were skipped.")
            return
        st.markdown("\n".join(f"- **{s['ticker']}**: {s['rule']} ({s['why']})" for s in sk))
        f = [x for x in snap.get("funnel") or [] if x["removed"]]
        if f:
            st.caption("Removed by each rule: " + ", ".join(f"{x['rule']} {x['removed']}" for x in f))


def page(snap: dict | None, msg: str, now, cfg) -> None:
    st.title("Earnings Evaluator")
    if snap is None:
        st.info(msg or "No snapshot yet. Run scan.bat (or `python -m scanner.run`) on your PC.")
        st.caption(FOOTER)
        return
    head = st.container()
    from ui.refresh import refresh
    refresh(snap["meta"].get("created"))
    size = size_picker()
    live, play = inplay.split(snap, now, size)
    with head:
        top_line(snap, now, cfg, len(live), size)
    if live:
        for i, c in enumerate(live, 1):
            card(c, i, f"live{i}")
    elif size and inplay.split(snap, now)[0]:
        st.info(f"No {SIZE_NAME[size].lower()} trades today ({size_label(size)}). Other sizes have trades: pick "
                "Any size to see them. Rules are never loosened to fill a size.", icon=":material/do_not_disturb_on:")
    else:
        st.info("No trades today. Every name failed at least one rule (see below). That's a valid result: the rules "
                "are never loosened to fill the page.", icon=":material/do_not_disturb_on:")
    if play:
        st.subheader("In play")
        st.caption("Past their enter-by time. Frozen exactly as the last scan before entry showed them, and kept until "
                   "their final exit. Never recalculated.")
        for j, c in enumerate(play, 1):
            card(c, None, f"play{j}", frozen=True)
    skipped(snap)
    st.caption(FOOTER)

"""Money vs. Mood: options-flow lean against what StockTwits, Reddit and news headlines sound like. Context only."""
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from core import chain as ch
from core import sentiment as sm
from ui import charts, data, live
from ui.theme import PLOT, empty, esc, note, num, plot_layout, stat

s = data.settings()
st.title("Money vs. Mood")
st.caption("Context only: nothing on this page feeds the rankings. Scoring reads tone, not facts, and sarcasm fools it.")

c1, c2 = st.columns([2, 1], vertical_alignment="bottom")
with c1:
    tkr = st.text_input("Ticker", value=st.session_state.get("dd_ticker") or "", placeholder="e.g. NVDA").strip().upper()
with c2:
    fetch = st.button("Fetch posts and flow", width="stretch", disabled=not tkr,
                      help="Live requests: StockTwits, Reddit, Yahoo news and the next few option expiries. Cached 15 minutes.")
if fetch and tkr:
    st.session_state["mood_ticker"] = tkr
if not tkr or st.session_state.get("mood_ticker") != tkr:
    empty("Type a ticker and press Fetch. Each source is fetched separately; one failing does not stop the others.")
    st.stop()

with st.spinner("Fetching posts…"):
    res = live.posts(tkr)
with st.spinner("Fetching option flow…"):
    exps, err = live.expirations(tkr)
    got = []
    for e in (exps or [])[: int(s.activity_expiries)]:
        c_, p_, sp, e_err = live.chain(tkr, e)
        if not e_err:
            got.append((e, c_, p_, sp))

all_posts = []
status = []
for name, (items, e) in res.items():
    status.append(f"{name}: {len(items)} items" if e is None else f"{name}: unavailable ({e})")
    all_posts += items
crowd = sm.score_posts(all_posts)
mood, avg = sm.crowd_lean(crowd)
if got:
    flow = ch.build_flow([(e, c, p) for e, c, p, _ in got], got[0][3])
    fl = ch.flow_lean(flow)
    money_lean = fl["lean"]
else:
    fl, money_lean = {}, "no data"
    status.append(f"Options flow: unavailable ({err or 'no chains loaded'})")

st.html('<div class="ee-hero">' + "".join([
    stat("Money (options flow)", esc(money_lean), "Out-of-the-money premium share in calls across the next expiries: "
         "60%+ bullish, 40% or less bearish." + (f" OTM call share {num(fl.get('otm_call_share'), 0)}%." if fl else "")),
    stat("Mood (posts)", esc(mood), f"Average tone {num(avg)} on a −1 to +1 scale, from {len(crowd)} items. "
         "±0.15 or beyond counts as a lean."),
    stat("Scorer", esc(sm.SCORER), "VADER sentiment with a trading-slang word list. StockTwits Bullish/Bearish tags override the text score."),
]) + "</div>")
st.markdown(f"**Reading:** {sm.money_vs_mood(money_lean, mood)}")
for line in status:
    (st.caption if "unavailable" not in line else note)(line)

if len(crowd):
    a, b = st.columns([1, 1])
    with a:
        g = crowd.groupby("group", observed=True)["score"].agg(["mean", "size"]).reset_index()
        fig = go.Figure(go.Bar(x=g["group"], y=g["mean"], text=[f"{m:+.2f} (n={n})" for m, n in zip(g["mean"], g["size"])],
                               textposition="outside",
                               marker=dict(color=[PLOT["good"] if v >= 0 else PLOT["bad"] for v in g["mean"]],
                                           pattern=dict(shape=["" if v >= 0 else "/" for v in g["mean"]]))))
        fig.update_yaxes(range=[-1, 1], title="average tone")
        fig.update_layout(title=dict(text="Tone by source", font=dict(size=13)))
        charts.show(plot_layout(fig, 300, legend=False), key="tone")
    with b:
        counts = crowd["mood"].value_counts().reindex(["bullish", "neutral", "bearish"]).fillna(0)
        fig = go.Figure(go.Bar(x=["▲ bullish", "■ neutral", "▼ bearish"], y=counts.values,
                               marker=dict(color=[PLOT["good"], PLOT["grey"], PLOT["bad"]],
                                           pattern=dict(shape=["", "", "/"]))))
        fig.update_layout(title=dict(text="Posts by tone", font=dict(size=13)))
        charts.show(plot_layout(fig, 300, legend=False), key="moodcount")
    st.dataframe(crowd[["source", "when", "score", "mood", "tag", "text"]].sort_values("when", ascending=False),
                 hide_index=True, height=420,
                 column_config={"score": st.column_config.NumberColumn(format="%+.2f"),
                                "text": st.column_config.TextColumn(width="large")})
else:
    empty("No posts from any source.")

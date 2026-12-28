"""Display only: the card's daily chart. Every line is labeled and drawn with its own dash style, so nothing relies on
color alone; Streamlit's theme handles light and dark."""
from __future__ import annotations

import plotly.graph_objects as go

SMA_STYLE = {20: "dot", 50: "solid", 100: "dash", 200: "longdash"}


def figure(c: dict) -> go.Figure:
    s = c["chart_series"]
    # rising candles hollow, falling filled: direction is readable without color
    fig = go.Figure(go.Candlestick(x=s["date"], open=s["open"], high=s["high"], low=s["low"], close=s["close"],
                                   name="Price", showlegend=False, increasing_fillcolor="rgba(0,0,0,0)"))
    for n, dash in SMA_STYLE.items():
        ys = s.get(f"sma{n}")
        if ys and any(v is not None for v in ys):
            fig.add_trace(go.Scatter(x=s["date"], y=ys, mode="lines", name=f"{n}-day SMA",
                                     line={"width": 1.4, "dash": dash}))
    lo = min(v for v in s["low"] if v is not None)
    hi = max(v for v in s["high"] if v is not None)
    span = hi - lo

    def hline(y, text, dash, width=1.0, pos="right"):
        if y is None or not (lo - span * 0.6 <= y <= hi + span * 0.6):
            return
        fig.add_hline(y=y, line={"dash": dash, "width": width}, opacity=0.75,
                      annotation_text=text, annotation_position=f"top {pos}", annotation_font_size=11)

    # hard levels near the price only, and levels too close to label apart share one label
    last = s["close"][-1]
    hard = sorted((lv for lv in (c.get("chart_levels") or {}).get("levels", [])
                   if lv["hard"] and abs(lv["price"] / last - 1) <= 0.15), key=lambda lv: lv["price"])
    groups: list[list[dict]] = []
    for lv in hard:
        if groups and lv["price"] - groups[-1][-1]["price"] <= span * 0.03:
            groups[-1].append(lv)
        else:
            groups.append([lv])
    for g in groups:
        y = sum(lv["price"] for lv in g) / len(g)
        names = " + ".join(dict.fromkeys(lv["label"].replace(" level", "") for lv in g))
        hline(y, f"Hard: {names} ${y:,.2f}", "dot", 1.2, "left")
    for b in c.get("breakevens") or []:
        hline(b, f"Breakeven ${b:,.2f}", "dash")
    for lo_t, hi_t in c.get("targets") or []:
        if lo_t is not None:
            hline(lo_t, f"Target ≥ ${lo_t:,.2f}" if hi_t is None else f"Target from ${lo_t:,.2f}", "solid", 2)
        if hi_t is not None:
            hline(hi_t, f"Target ≤ ${hi_t:,.2f}" if lo_t is None else f"Target to ${hi_t:,.2f}", "solid", 2)
    for sp in c.get("stops") or []:
        hline(sp["price"], f"{sp['label']} ${sp['price']:,.2f}", "dashdot", 2)
    fig.update_layout(height=460, margin={"l": 8, "r": 8, "t": 8, "b": 8}, xaxis_rangeslider_visible=False,
                      legend={"orientation": "h", "y": -0.12}, hovermode="x unified")
    return fig

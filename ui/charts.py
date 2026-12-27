"""Plotly figures. Colors follow ui.theme.PLOT; meaning is always repeated in hover text or labels."""
from __future__ import annotations

import numpy as np
import plotly.graph_objects as go
import streamlit as st

from ui.theme import PLOT, plot_layout


def reactions(history: list[dict]) -> go.Figure:
    h = sorted(history, key=lambda r: r["date"])
    x = [r["date"] for r in h]
    mv = [r["move"] for r in h]
    sq = [bool(r.get("same_quarter")) for r in h]
    fig = go.Figure()
    fig.add_bar(x=x, y=mv, name="Reaction (close to close)",
                marker=dict(color=[PLOT["good"] if v >= 0 else PLOT["bad"] for v in mv],
                            line=dict(color=["#111" if s else "rgba(0,0,0,0)" for s in sq], width=1.5),
                            pattern=dict(shape=["" if v >= 0 else "/" for v in mv])),
                customdata=[[r["session"], r["method"], r.get("gap"), r.get("drift5"), r.get("drift20"),
                             "same quarter" if s else ""] for r, s in zip(h, sq)],
                hovertemplate="%{x}<br>move %{y:+.1f}%<br>gap %{customdata[2]:+.1f}%  5d drift %{customdata[3]:+.1f}%"
                              "  20d drift %{customdata[4]:+.1f}%<br>%{customdata[0]} (%{customdata[1]}) %{customdata[5]}<extra></extra>")
    fig.add_scatter(x=x, y=[r.get("gap") for r in h], mode="markers", name="Opening gap",
                    marker=dict(symbol="diamond", size=7, color=PLOT["grey"]), hoverinfo="skip")
    fig.add_scatter(x=x, y=[r.get("drift20") for r in h], mode="markers", name="20-day drift after", visible="legendonly",
                    marker=dict(symbol="x", size=7, color=PLOT["crush"]), hoverinfo="skip")
    fig.update_yaxes(title="% move", ticksuffix="%", zeroline=True)
    fig.update_layout(bargap=0.25, title=dict(text="Past earnings reactions (outlined = same quarter)", font=dict(size=13)))
    return plot_layout(fig, 380)


def model_fit(model: dict, implied_pct: float | None, past_moves: list[float]) -> go.Figure:
    fig = go.Figure()
    hist = model.get("histogram") or {}
    if hist.get("edges"):
        e = np.asarray(hist["edges"])
        fig.add_bar(x=(e[:-1] + e[1:]) / 2, y=hist["density"], width=np.diff(e), name="Blended model (20k sims)",
                    marker=dict(color=PLOT["grey"], opacity=0.35), hovertemplate="%{x:.1f}%: %{y:.3f}<extra></extra>")
    pdfs = model.get("pdfs") or {}
    colors = [PLOT["crush"], PLOT["good"], PLOT["move"]]
    dashes = ["solid", "dash", "dot"]
    for i, (name, y) in enumerate((pdfs.get("curves") or {}).items()):
        fig.add_scatter(x=pdfs["grid"], y=y, mode="lines", name=name,
                        line=dict(color=colors[i % 3], dash=dashes[i % 3], width=2))
    if past_moves:
        fig.add_scatter(x=past_moves, y=[0] * len(past_moves), mode="markers", name="Past moves",
                        marker=dict(symbol="line-ns-open", size=14, color=PLOT["bad"]),
                        hovertemplate="%{x:+.1f}%<extra>past move</extra>")
    if implied_pct:
        for v in (-implied_pct, implied_pct):
            fig.add_vline(x=v, line=dict(color=PLOT["crush"], dash="dash", width=1))
        fig.add_annotation(x=implied_pct, y=1, yref="paper", text=f"implied ±{implied_pct:.1f}%", showarrow=False,
                           xanchor="left", font=dict(size=11, color=PLOT["crush"]))
    exp = model.get("expected_abs")
    if exp:
        for v in (-exp, exp):
            fig.add_vline(x=v, line=dict(color=PLOT["good"], dash="dot", width=1))
        fig.add_annotation(x=-exp, y=1, yref="paper", text=f"model ±{exp:.1f}%", showarrow=False, xanchor="right",
                           font=dict(size=11, color=PLOT["good"]))
    fig.update_xaxes(title="reaction move", ticksuffix="%")
    fig.update_yaxes(title="density", showticklabels=False)
    fig.update_layout(title=dict(text="Model fit vs past moves", font=dict(size=13)))
    return plot_layout(fig, 400)


def payoff(curves: dict, implied_pct: float | None, replay_moves: list, replay_pnl: list, breakevens_pct: list,
           title: str) -> go.Figure:
    fig = go.Figure()
    mv = curves["moves"]
    if implied_pct:
        fig.add_vrect(x0=-implied_pct, x1=implied_pct, fillcolor=PLOT["crush"], opacity=0.08, line_width=0,
                      annotation_text=f"implied ±{implied_pct:.1f}%", annotation_position="top left",
                      annotation_font_size=11)
    if curves.get("after") is not None:
        fig.add_scatter(x=mv, y=curves["after"], mode="lines", name="Next close after the IV crush",
                        line=dict(color=PLOT["good"], width=2.5),
                        hovertemplate="%{x:+.1f}%: %{y:$,.0f}<extra>after crush</extra>")
    fig.add_scatter(x=mv, y=curves["expiry"], mode="lines", name="At expiry", line=dict(color=PLOT["grey"], dash="dash"),
                    hovertemplate="%{x:+.1f}%: %{y:$,.0f}<extra>at expiry</extra>")
    if replay_moves:
        fig.add_scatter(x=replay_moves, y=replay_pnl, mode="markers", name="Past moves, replayed",
                        marker=dict(size=9, color=PLOT["bad"], symbol="circle-open", line=dict(width=2)),
                        hovertemplate="past move %{x:+.1f}% → %{y:$,.0f}<extra>replay, not a backtest</extra>")
    for b in breakevens_pct or []:
        fig.add_vline(x=b, line=dict(color=PLOT["grey"], width=1, dash="dot"))
    fig.add_hline(y=0, line=dict(color=PLOT["grey"], width=1))
    fig.update_xaxes(title="stock move from today", ticksuffix="%")
    fig.update_yaxes(title="P&L per contract", tickprefix="$")
    fig.update_layout(title=dict(text=title, font=dict(size=13)))
    return plot_layout(fig, 370)


def runup(r: dict) -> go.Figure:
    days = ["5 days", "10 days", "20 days"]
    raw = [r.get("chg5"), r.get("chg10"), r.get("chg20")]
    rel = [r.get("vs_spy5"), r.get("vs_spy10"), r.get("vs_spy20")]
    fig = go.Figure()
    fig.add_bar(x=days, y=raw, name="Stock", marker_color=PLOT["good"], text=[f"{v:+.1f}%" if v is not None else "–" for v in raw],
                textposition="outside")
    fig.add_bar(x=days, y=rel, name="Minus SPY", marker=dict(color=PLOT["move"], pattern=dict(shape="/")),
                text=[f"{v:+.1f}" if v is not None else "–" for v in rel], textposition="outside")
    fig.update_yaxes(ticksuffix="%")
    fig.update_layout(barmode="group", title=dict(text="Run-up into the report", font=dict(size=13)))
    return plot_layout(fig, 280)


def term(front: dict | None, nxt: dict | None, front_exp: str, next_exp: str | None) -> go.Figure:
    xs, ys = [], []
    if front:
        xs.append(f"front {front_exp}"), ys.append(front.get("iv"))
    if nxt:
        xs.append(f"next {next_exp}"), ys.append(nxt.get("iv"))
    fig = go.Figure(go.Bar(x=xs, y=[(v or 0) * 100 for v in ys], marker_color=[PLOT["crush"], PLOT["grey"]][:len(xs)],
                           text=[f"{(v or 0) * 100:.1f}%" for v in ys], textposition="outside"))
    fig.update_yaxes(title="ATM IV", ticksuffix="%")
    fig.update_layout(title=dict(text="Term structure (our IV from bid/ask mid)", font=dict(size=13)))
    return plot_layout(fig, 260, legend=False)


PLOT_CONFIG = {"displayModeBar": False, "responsive": True, "scrollZoom": False}


def show(fig: go.Figure, key: str) -> None:
    """Render a figure without the toolbar (it covers titles on phones). Hover and tap still show values."""
    st.plotly_chart(fig, key=key, config=PLOT_CONFIG)

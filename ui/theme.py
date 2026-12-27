"""Look and feel: CSS for HTML cards (light and dark), number formatting, small HTML builders.

Colors never carry meaning alone: every colored value also has a sign, an arrow or a word.
Blue = favorable, orange = unfavorable (color-blind safe), violet = IV Crush, amber = Big Move.
"""
from __future__ import annotations

import html
import math

import streamlit as st

PLOT = {"good": "#3b82f6", "bad": "#f08a3c", "crush": "#7c5cf0", "move": "#d89a2b", "grey": "#8a94a6"}


def inject_css() -> None:
    """Theme-agnostic: neutral translucent surfaces and inherited text, so light and dark both read well."""
    st.html("""<style>
:root { --ee-card:rgba(128,128,128,.07); --ee-border:rgba(128,128,128,.28); --ee-text:inherit;
  --ee-muted:rgba(128,128,128,1); --ee-good:#3b82f6; --ee-bad:#e2772b; --ee-crush:#7c5cf0; --ee-move:#d89a2b;
  --ee-chip:rgba(128,128,128,.16); --ee-warn-bg:rgba(216,154,43,.16); --ee-warn:inherit; }
.block-container { padding-top: 2.2rem; padding-bottom: 3rem; max-width: 1400px; }
.ee-grid { display:grid; grid-template-columns: repeat(auto-fill, minmax(300px, 1fr)); gap: 14px; }
.ee-card { background:var(--ee-card); border:1px solid var(--ee-border); border-radius:14px; padding:14px 16px;
  color:var(--ee-text); font-size:0.88rem; line-height:1.35; box-shadow: 0 1px 2px rgba(0,0,0,.04); position:relative; }
.ee-card.crush { border-top:4px solid var(--ee-crush); }
.ee-card.move { border-top:4px solid var(--ee-move); }
.ee-card.paper { border-top:4px solid var(--ee-good); }
.ee-head { display:flex; justify-content:space-between; align-items:baseline; gap:8px; }
.ee-tkr { font-size:1.35rem; font-weight:750; letter-spacing:.3px; }
.ee-co { color:var(--ee-muted); font-size:.78rem; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; max-width:190px; }
.ee-sub { color:var(--ee-muted); font-size:.78rem; margin:2px 0 8px; }
.ee-struct { font-weight:650; margin:6px 0 2px; }
.ee-legs { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size:.8rem;
  background:var(--ee-chip); border-radius:8px; padding:4px 8px; display:inline-block; margin-bottom:8px; }
.ee-kv { display:grid; grid-template-columns: repeat(3, 1fr); gap:6px 10px; margin:6px 0; }
.ee-kv div { cursor:help; }
.ee-k { color:var(--ee-muted); font-size:.7rem; text-transform:uppercase; letter-spacing:.4px; }
.ee-v { font-weight:650; font-size:.98rem; font-variant-numeric: tabular-nums; }
.ee-pos { color:var(--ee-good); } .ee-neg { color:var(--ee-bad); }
.ee-chip { display:inline-block; padding:1px 8px; border-radius:999px; font-size:.72rem; font-weight:650;
  background:var(--ee-chip); color:var(--ee-text); margin-right:4px; cursor:help; white-space:nowrap; }
.ee-chip.good { border:1px solid var(--ee-good); } .ee-chip.thin { border:1px dashed var(--ee-bad); }
.ee-chip.bad { border:1px dotted var(--ee-bad); color:var(--ee-bad); }
.ee-chip.crush { background:var(--ee-crush); color:#fff; } .ee-chip.move { background:var(--ee-move); color:#111; }
.ee-reason { border-top:1px solid var(--ee-border); margin-top:8px; padding-top:8px; color:var(--ee-text); font-size:.82rem; }
.ee-bar { height:8px; border-radius:6px; background:var(--ee-chip); position:relative; margin:4px 0 2px; overflow:hidden; }
.ee-bar span { position:absolute; top:0; bottom:0; border-radius:6px; }
.ee-hero { display:flex; flex-wrap:wrap; gap:10px; margin: 2px 0 12px; }
.ee-stat { background:var(--ee-card); border:1px solid var(--ee-border); border-radius:12px; padding:8px 14px; min-width:120px; cursor:help; }
.ee-stat .ee-v { font-size:1.15rem; }
.ee-note { background:var(--ee-warn-bg); color:var(--ee-warn); border-radius:10px; padding:8px 12px; font-size:.84rem; margin:6px 0; }
.ee-empty { border:1px dashed var(--ee-border); border-radius:14px; padding:22px; text-align:center; color:var(--ee-muted); }
.ee-funnel { display:flex; flex-wrap:wrap; gap:4px; align-items:center; font-size:.78rem; color:var(--ee-muted); margin:4px 0 10px; }
.ee-funnel b { color:var(--ee-text); font-variant-numeric: tabular-nums; }
.ee-funnel .arrow { opacity:.5; }
.ee-list li { margin-bottom:4px; }
.ee-prob { display:flex; height:26px; border-radius:8px; overflow:hidden; font-size:.75rem; font-weight:650; margin:6px 0; }
.ee-prob div { display:flex; align-items:center; justify-content:center; color:#fff; white-space:nowrap; }
.ee-footer { color:var(--ee-muted); font-size:.75rem; text-align:center; margin-top:28px; border-top:1px solid var(--ee-border); padding-top:10px; }
@media (max-width: 640px) {
  .block-container { padding: 1rem .7rem 3rem; }
  h1 { font-size: 1.6rem !important; padding-bottom: .3rem !important; }
  h4 { font-size: 1.05rem !important; }
  .ee-grid { grid-template-columns: 1fr; gap: 10px; }
  .ee-card { padding: 12px 12px; font-size: .86rem; }
  .ee-kv { grid-template-columns: repeat(2, 1fr); }
  .ee-tkr { font-size: 1.15rem; }
  .ee-co { max-width: 150px; }
  .ee-hero { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px; }
  .ee-stat { min-width: 0; padding: 7px 10px; }
  .ee-stat .ee-v { font-size: 1rem; overflow-wrap: anywhere; }
  .ee-funnel { font-size: .72rem; }
  .ee-prob { font-size: .66rem; }
  [data-testid="stDataFrame"] { font-size: .8rem; }
}
</style>""")


# ---------------------------------------------------------------- formatting
def bad(v) -> bool:
    return v is None or (isinstance(v, float) and (math.isnan(v)))


def esc(s) -> str:
    return html.escape(str(s), quote=True)


def money(v, signed: bool = False, dec: int = 0) -> str:
    if bad(v):
        return "–"
    if isinstance(v, float) and math.isinf(v):
        return "unlimited"
    sign = ("+" if v > 0 else "−" if v < 0 else "") if signed else ("−" if v < 0 else "")
    return f"{sign}${abs(v):,.{dec}f}"


def pct(v, dec: int = 1, signed: bool = False, frac: bool = False) -> str:
    if bad(v):
        return "–"
    v = v * 100 if frac else v
    sign = ("+" if v > 0 else "−" if v < 0 else "") if signed else ("−" if v < 0 else "")
    return f"{sign}{abs(v):.{dec}f}%"


def num(v, dec: int = 2) -> str:
    return "–" if bad(v) else f"{v:,.{dec}f}"


def signed_class(v) -> str:
    return "" if bad(v) else "ee-pos" if v > 0 else "ee-neg" if v < 0 else ""


def kv(label: str, value: str, tip: str, cls: str = "") -> str:
    return (f'<div title="{esc(tip)}"><div class="ee-k">{esc(label)}</div>'
            f'<div class="ee-v {cls}">{value}</div></div>')


def chip(text: str, tip: str, cls: str = "") -> str:
    return f'<span class="ee-chip {cls}" title="{esc(tip)}">{esc(text)}</span>'


TIER_TIP = {"Good": "Good liquidity: ATM spread within your limit and open interest at or above the minimum.",
            "Thin": "Thin liquidity: wider ATM spread. Fills may be worse than assumed.",
            "Untradeable": "Untradeable: spread too wide or open interest too low. Quotes here are unreliable."}
TIER_CLS = {"Good": "good", "Thin": "thin", "Untradeable": "bad"}
TIER_ICON = {"Good": "● Good", "Thin": "◐ Thin", "Untradeable": "○ Untradeable"}


def tier_chip(tier: str) -> str:
    return chip(TIER_ICON.get(tier, tier or "?"), TIER_TIP.get(tier, ""), TIER_CLS.get(tier, ""))


def stat(label: str, value: str, tip: str, cls: str = "") -> str:
    return f'<div class="ee-stat" title="{esc(tip)}"><div class="ee-k">{esc(label)}</div><div class="ee-v {cls}">{value}</div></div>'


def note(text: str) -> None:
    st.html(f'<div class="ee-note">{esc(text)}</div>')


def empty(text: str) -> None:
    st.html(f'<div class="ee-empty">{esc(text)}</div>')


def funnel_html(funnel: list) -> str:
    parts = []
    for i, (name, n) in enumerate(funnel):
        removed = funnel[i - 1][1] - n if i else None
        tip = f"{n} names left after '{name}'" + (f"; this gate removed {removed}" if removed is not None else "")
        parts.append(f'<span title="{esc(tip)}">{esc(name)} <b>{n}</b>'
                     + (f' <span style="opacity:.7">(−{removed})</span>' if removed else "") + "</span>")
    return '<div class="ee-funnel">' + ' <span class="arrow">›</span> '.join(parts) + "</div>"


def footer() -> None:
    st.html('<div class="ee-footer">Research tool, not financial advice. It never places orders. '
            'Quotes can be delayed or wrong; check them with your broker before trading.</div>')


def plot_layout(fig, height: int = 320, legend: bool = True):
    fig.update_layout(height=height, margin=dict(l=10, r=10, t=40, b=20), hovermode="closest",
                      legend=dict(orientation="h", yanchor="top", y=-0.24, x=0, font=dict(size=10)) if legend else None,
                      showlegend=legend, font=dict(size=12))
    return fig

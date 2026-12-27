"""HTML card builders for Today's Setups and the paper screener."""
from __future__ import annotations

from ui.data import fmt_time
from ui.theme import bad, chip, esc, kv, money, num, pct, signed_class, tier_chip

MODE_CLS = {"IV Crush": "crush", "Big Move": "move"}


def setup_card(c: dict, held: bool = False) -> str:
    t = c["trade"]
    rep = c.get("report") or {}
    mode = c["mode"]
    credit = t["net_fill"] < 0
    flags = []
    if held:
        flags.append(chip("★ in My Trades", "You recorded an open trade on this name; see its game plan on My Trades.", "crush"))
    if not rep.get("confirmed", True):
        flags.append(chip("date unconfirmed", "Calendar sources disagree or the date is an estimate; see Deep Dive."))
    if c.get("ratios_disagree"):
        flags.append(chip("ratios disagree", f"The model says {c.get('ratio_label')}, the plain same-quarter average "
                                             f"says {c.get('ratio_sameq_label')} (ratio {num(c.get('ratio_sameq'))})."))
    if t.get("edge_uncertain"):
        flags.append(chip("edge uncertain", "The bootstrap EV range crosses zero: the edge may not be real."))
    ev_rng = f"{money(t.get('ev_lo'), True)} to {money(t.get('ev_hi'), True)}"
    session = rep.get("assumed_session") or rep.get("session") or "?"
    implied, model = c.get("implied_abs_pct"), c.get("expected_abs_pct")
    label = c.get("ratio_label", "")
    arrow = "▲" if label == "rich" else "▼" if label == "cheap" else "•"
    return f"""
<div class="ee-card {MODE_CLS.get(mode, '')}">
  <div class="ee-head"><span class="ee-tkr">{esc(c['ticker'])}</span>{tier_chip(c.get('tier'))}</div>
  <div class="ee-co" title="{esc(c.get('company', ''))}">{esc(c.get('company', ''))}</div>
  <div class="ee-sub" title="Report date and session; enter by the close of the last session before the news.">
    Reports {esc(rep.get('report_date', '?'))} {esc(session)} · enter by {esc(fmt_time(c.get('enter_by')))}</div>
  <div class="ee-struct">{esc(t['structure'])} <span style="font-weight:400;color:var(--ee-muted)">exp {esc(c.get('expiry1', ''))}</span></div>
  <div class="ee-legs" title="+ = buy, − = sell. C = call, P = put. Defined risk: every short leg is covered.">{esc(t['legs'])}</div>
  <div class="ee-kv">
    {kv('Credit' if credit else 'Debit', money(abs(t['net_fill'])), 'Per contract at your assumed fill (mid worsened by part of the half-spread). Mid: ' + money(abs(t['net_mid'])))}
    {kv('Max loss', money(t['max_loss']), 'Worst case per contract at expiry, at your fill, including commissions both ways.')}
    {kv('EV at fill', money(t['ev_fill'], True), 'Average P&L per contract at the next close after the IV crush, over 20,000 simulated moves, at your fill, after commissions.', signed_class(t['ev_fill']))}
    {kv('EV range', ev_rng, '5th to 95th percentile of EV across 200 bootstrap resamples of past moves.')}
    {kv('P(profit)', pct(t['p_profit'], 0, frac=True), 'Share of simulated moves that end in profit at the next close.')}
    {kv('EV / risk', pct(t.get('ev_per_risk'), 1, True, frac=True), 'EV at fill divided by max loss. This is what ranks the cards.', signed_class(t.get('ev_per_risk')))}
  </div>
  <div title="Options imply the first number (event part isolated from base volatility); the stock's own history, through the model blend, suggests the second.">
    <span class="ee-k">Implied vs expected</span>
    <span class="ee-v">±{num(implied, 1)}% vs ±{num(model, 1)}%</span>
    {chip(f'{arrow} {label} {num(c.get("ratio"))}', 'Implied ÷ expected. Below the cheap limit options look cheap; above the rich limit they look rich.', MODE_CLS.get(mode, ''))}
  </div>
  <div style="margin-top:6px">{''.join(flags)}</div>
  <div class="ee-reason">{esc(c.get('reason', ''))}</div>
</div>"""


def cards_grid(cards: list[dict], held: set | None = None) -> str:
    held = held or set()
    return '<div class="ee-grid">' + "".join(setup_card(c, c["ticker"] in held) for c in cards) + "</div>"


def paper_card(t: str, r: dict, p: dict, weights_note: str) -> str:
    f = p.get("features") or {}
    tr = p.get("trade") or {}
    q = p.get("quintile", "-")
    st = p.get("straddle") or {}
    ev = tr.get("ev_fill")
    return f"""
<div class="ee-card paper">
  <div class="ee-head"><span class="ee-tkr">{esc(t)}</span>
    {chip(f'{q} · score {num(p.get("score"))}', 'Paper heuristic, not fitted. ' + weights_note)}</div>
  <div class="ee-co">{esc(r.get('company', ''))}</div>
  <div class="ee-sub">Reports {esc((r.get('report') or {}).get('report_date', '?'))} · sell t−1, close t+1 ({esc(p.get('exit_date', '?'))}) · exp {esc(p.get('front', '?'))}</div>
  <div class="ee-kv">
    {kv('Kink', num(f.get('kink'), 3), 'Front ATM IV ÷ next ATM IV − 1. Larger = more event premium in the front month (the main signal in the paper).', signed_class(f.get('kink')))}
    {kv('IV / HV20', num(f.get('iv_hv')), 'Front ATM IV ÷ 20-day realized volatility.')}
    {kv('Straddle', pct(f.get('implied_move')), 'ATM straddle mid ÷ stock price.')}
    {kv('Spread', pct(st.get('spread_pct')), 'Straddle bid-ask spread as % of its mid.')}
    {kv('Fly EV', money(ev, True), 'Defined-risk version (iron butterfly): EV at your fill at the t+1 close, after commissions.', signed_class(ev))}
    {kv('Fly max loss', money(tr.get('max_loss')), 'Iron butterfly max loss per contract, at your fill, with commissions.')}
  </div>
</div>"""


def prob_bar(p_down: float, p_flat: float, p_up: float, band: float | None) -> str:
    def seg(v, color, text):
        return (f'<div style="width:{max(v, 0) * 100:.1f}%;background:{color}" '
                f'title="{esc(text)} {v:.0%}">{esc(text)} {v:.0%}</div>' if v >= 0.06 else
                f'<div style="width:{max(v, 0) * 100:.1f}%;background:{color}" title="{esc(text)} {v:.0%}"></div>')
    b = f"±{band:.1f}%" if band is not None and not bad(band) else "the band"
    return ('<div class="ee-prob">' + seg(p_down, "#c2560c", "▼ down") + seg(p_flat, "#6b7280", f"■ flat ({b})")
            + seg(p_up, "#1f6feb", "▲ up") + "</div>")

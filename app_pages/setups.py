"""Today's Setups: IV Crush, Big Move and the paper short-straddle screener, from the latest snapshot."""
import math

import pandas as pd
import streamlit as st

from core import paper as paper_mod
from core import ranking
from core import trading_calendar as tc
from core.logs import load_straddles
from ui import data
from ui.cards import cards_grid, paper_card
from ui.theme import chip, empty, esc, funnel_html, money, note, num, pct, stat

snap, msg = data.load_snapshot()
s = data.settings()

# ---------------------------------------------------------------- sidebar: gate thresholds
with st.sidebar:
    st.subheader("Gates", help="Every name must pass every gate. Changing these re-ranks the snapshot instantly; "
                                "structures and strikes only change with a new scan.")
    rich = st.slider("Rich if implied ÷ expected above", 1.0, 2.5, float(s.rich_ratio), 0.05,
                     help="IV Crush needs options priced for a bigger move than the stock's history suggests.")
    cheap = st.slider("Cheap if implied ÷ expected below", 0.3, 1.0, float(s.cheap_ratio), 0.05,
                      help="Big Move needs options priced for a smaller move than history suggests.")
    pex = st.slider("Big Move: P(move beats implied) above", 0.30, 0.70, float(s.big_move_min_p_exceed), 0.01,
                    help="From the model blend: chance the reaction is larger than the implied move.")
    good = st.slider("Good liquidity: ATM spread ≤ %", 2.0, 20.0, float(s.good_max_spread), 1.0)
    thin = st.slider("Thin liquidity: ATM spread ≤ %", 5.0, 50.0, float(s.thin_max_spread), 1.0)
    oi = st.number_input("Min ATM open interest (call + put)", 0, 5000, int(s.min_atm_oi), 50)
    show_u = st.toggle("Show Untradeable names", s.show_untradeable,
                       help="Off by default: their quotes are too wide or too thin to trust.")
    n_cards = st.slider("Cards per tab", 1, 20, min(int(s.max_cards), 20),
                        help="The best cards by EV at your fill ÷ max loss are the ones shown.")
    st.radio("Order cards by", [ranking.BY_EXPIRY, ranking.BY_EV], key="card_order",
                     help="Changes only the order. Which cards appear always comes from EV ÷ max loss; each card "
                          "shows its rank.")
    if st.button("Reset to defaults", width="stretch"):
        st.session_state.pop("settings", None)
        st.rerun()
    data.update_settings(rich_ratio=rich, cheap_ratio=cheap, big_move_min_p_exceed=pex, good_max_spread=good,
                         thin_max_spread=thin, min_atm_oi=oi, show_untradeable=show_u, max_cards=n_cards)
    s = data.settings()

st.title("Today's Setups")
st.caption("Gate thresholds live in the sidebar (tap » at the top left on a phone).")
from ui.scan import scan_panel
scan_panel(s)
if snap is None:
    empty(f"No snapshot yet. {msg} Press Run scan now to create one.")
    st.stop()

meta = snap["meta"]
mkt_now = tc.market_open(pd.Timestamp.now(tz=tc.ET))
days = meta.get("days") or []
hero = [
    stat("Snapshot", esc(data.fmt_time(meta.get("created"))), "When the last scan ran. The app scans only when you press Run scan now, never on load."),
    stat("Age", esc(data.age_text(meta.get("created"))), "How old these quotes are."),
    stat("Market now", "● open" if mkt_now else "○ closed", "NYSE calendar, including holidays and early closes."),
    stat("Scan type", "indicative" if meta.get("indicative") else "live",
         "Scans outside market hours use stale quotes: indicative, and never logged to the scorecard."),
    stat("Reports covered", esc(f"{days[0]} to {days[-1]}" if days else "–"), "Trading days in the earnings calendar for this scan."),
    stat("Names scanned", str(meta.get("n_tickers", 0)), f"Data source: {meta.get('provider', '?')}"),
]
st.html('<div class="ee-hero">' + "".join(hero) + "</div>")
if meta.get("indicative"):
    note("Indicative scan: run outside market hours, so bid/ask quotes are stale or missing. Treat every number "
         "as a sketch, and re-check during market hours before acting.")
if meta.get("problems"):
    with st.expander(f"Data problems in this scan ({len(meta['problems'])})"):
        for p in meta["problems"]:
            st.write("•", p)


@st.cache_data(show_spinner=False)
def _rerank(created: str, settings_items: tuple, now_bucket: str):
    from core.settings import Settings
    snap_, _ = data.load_snapshot()
    return ranking.rerank(list(snap_["tickers"].values()), Settings.from_dict(dict(settings_items)),
                          now=pd.Timestamp(now_bucket))


now_bucket = pd.Timestamp.now(tz=tc.ET).floor("5min").isoformat()
items = tuple(sorted((k, v) for k, v in s.to_dict().items() if not isinstance(v, dict)))
rk = _rerank(meta.get("created"), items, now_bucket)


def deep_dive_buttons(tickers: list[str], key: str) -> None:
    if not tickers:
        return
    pick = st.pills("Open in Deep Dive", tickers, key=f"dd_{key}", label_visibility="collapsed")
    if pick:
        st.session_state["dd_ticker"] = pick
        st.switch_page("app_pages/deep_dive.py")


tabs = st.tabs(["IV Crush", "Big Move", "Short Straddle (paper)", "All names"])
blurb = {"IV Crush": "Options price in **more** than this stock usually moves → sell premium, always with defined risk.",
         "Big Move": "Options price in **less** than this stock usually moves → buy premium."}
for tab, mode in zip(tabs[:2], ranking.MODES):
    with tab:
        st.caption(blurb[mode])
        st.html(funnel_html(rk["funnel"][mode]))
        cards = ranking.show_cards(rk["cards"][mode], s.max_cards, st.session_state.get("card_order", ranking.BY_EXPIRY))
        if cards:
            st.html(cards_grid(cards))
            st.caption("Open a name in Deep Dive:")
            deep_dive_buttons([c["ticker"] for c in cards], mode)
        else:
            empty("No good setups today. Every name failed at least one gate (counts above). "
                  "That is a valid result: the filters are not loosened to fill this page.")

# ---------------------------------------------------------------- paper screener
with tabs[2]:
    st.html('<div class="ee-note"><b>Paper heuristic, not fitted.</b> Ranked like Gallardo Loya (SSRN 6522038): '
            'eight features at t−1, quintiles Q1 (most overpriced) to Q5. The paper sells naked straddles at t−1 and '
            'closes at t+1; here every suggested trade is the defined-risk <b>iron butterfly</b>. Weights and directions '
            'are assumptions (only the paper\'s abstract was available) and you can edit them below. This tab never '
            'changes the IV Crush or Big Move ranking.</div>')
    names = {t: r for t, r in snap["tickers"].items() if r.get("paper")}
    elig = {t: r for t, r in names.items() if r["paper"].get("eligible")}
    if not names:
        empty("This snapshot has no paper-screener data. Re-run the scanner to add it.")
    else:
        with st.expander("Heuristic weights and directions"):
            st.caption("Score = weighted average of each feature's percentile in the pool (current names plus logged "
                       "history), flipped for features where lower is better. Missing features are skipped.")
            w = dict(s.paper_weights)
            sg = dict(s.paper_signs)
            cols = st.columns(4)
            for i, (k, (lab, code, _)) in enumerate(paper_mod.FEATURES.items()):
                with cols[i % 4]:
                    w[k] = st.number_input(f"{code} {lab}", 0.0, 10.0, float(w.get(k, 1.0)), 0.2, key=f"w_{k}")
                    sg[k] = 1 if st.toggle("higher = better to sell", sg.get(k, 1) > 0, key=f"s_{k}") else -1
            data.update_settings(paper_weights=w, paper_signs=sg)
            s = data.settings()

        c1, c2, c3, c4 = st.columns(4)
        lo_d = min(pd.Timestamp(r["report"]["report_date"]) for r in names.values() if r.get("report"))
        hi_d = max(pd.Timestamp(r["report"]["report_date"]) for r in names.values() if r.get("report"))
        with c1:
            win = st.date_input("Report dates", (lo_d.date(), hi_d.date()), lo_d.date(), hi_d.date())
        with c2:
            min_cap = st.select_slider("Min market cap", [100e6, 300e6, 1e9, 2e9, 10e9, 50e9],
                                       value=max(100e6, s.paper_min_market_cap),
                                       format_func=lambda v: f"${v / 1e9:g}B" if v >= 1e9 else f"${v / 1e6:g}M")
        with c3:
            min_px = st.slider("Min price", 5.0, 100.0, float(s.paper_min_price), 1.0)
        with c4:
            max_spr = st.slider("Max straddle spread %", 2.0, 40.0, float(s.paper_max_spread_pct), 1.0)
        top = st.segmented_control("Show", ["Q1", "Q1+Q2", "All quintiles"], default=s.paper_top
                                   if s.paper_top in ("Q1", "Q1+Q2") else "Q1")
        data.update_settings(paper_top=top if top in ("Q1", "Q1+Q2") else s.paper_top, paper_max_spread_pct=max_spr)

        # re-score with the current weights against the logged history
        rows = [{"ticker": t, **r["paper"]["features"]} for t, r in elig.items()]
        hist = load_straddles(data.DATA_DIR / "straddle_log.csv")
        hist_f = hist.rename(columns={f"f_{k}": k for k in paper_mod.FEATURES})[list(paper_mod.FEATURES)] if len(hist) else None
        if rows:
            cur = pd.DataFrame(rows)
            sc = paper_mod.heuristic_scores(cur, s.paper_weights, s.paper_signs, pool=hist_f)
            pool_sc = paper_mod.heuristic_scores(hist_f, s.paper_weights, s.paper_signs, pool=cur)["score"] \
                if hist_f is not None and len(hist_f) else None
            q, n_pool, reliable = paper_mod.quintiles(sc["score"], pool_sc)
            sc["quintile"] = q.values
            for _, r in sc.iterrows():
                elig[r["ticker"]]["paper"].update(score=r["score"], quintile=r["quintile"], n_features=r["n_features"])
        else:
            n_pool, reliable = 0, False

        d0, d1 = (win if isinstance(win, tuple) and len(win) == 2 else (lo_d.date(), hi_d.date()))
        keep_q = {"Q1": {"Q1"}, "Q1+Q2": {"Q1", "Q2"}}.get(top, {"Q1", "Q2", "Q3", "Q4", "Q5"})
        shown = []
        for t, r in elig.items():
            p = r["paper"]
            rd = pd.Timestamp(r["report"]["report_date"]).date()
            cap = r.get("market_cap")
            spr = (p.get("straddle") or {}).get("spread_pct")
            if not (d0 <= rd <= d1) or (cap is not None and cap < min_cap) or (r.get("spot") or 0) < min_px:
                continue
            if spr is None or spr > max_spr or p.get("quintile") not in keep_q:
                continue
            shown.append((t, r))
        shown.sort(key=lambda x: -(x[1]["paper"].get("score") or 0))

        kinks = [r["paper"]["features"].get("kink") for r in elig.values()]
        kinks = [k for k in kinks if k is not None and not (isinstance(k, float) and math.isnan(k))]
        st.html('<div class="ee-hero">' + "".join([
            stat("Events in window", str(len(names)), "Names in this snapshot with a paper-screener block."),
            stat("Pass the paper universe", str(len(elig)), "Price > $5, market cap > $100M, expiry 7-45 days after the report, two-sided ATM quotes."),
            stat("Average kink", num(sum(kinks) / len(kinks), 3) if kinks else "–", "Front ATM IV ÷ next ATM IV − 1, averaged over eligible names."),
            stat("VIX", num(meta.get("vix"), 1), "Latest VIX close at scan time."),
            stat("Quintile pool", f"{n_pool}" + ("" if reliable else " (small)"),
                 f"Quintiles need at least {paper_mod.MIN_POOL_FOR_QUINTILES} scored names (current plus logged) to be meaningful."),
        ]) + "</div>")
        if not reliable:
            note(f"Only {n_pool} scored names in the pool, so quintile labels are unreliable. They firm up as live "
                 "scans log more names.")
        wn = "Weights: " + ", ".join(f"{paper_mod.FEATURES[k][1]} {v:g}" for k, v in s.paper_weights.items())
        top12 = shown[:12]                       # best 12 by paper score; display order follows the sidebar choice
        if st.session_state.get("card_order", ranking.BY_EXPIRY) == ranking.BY_EXPIRY:
            top12 = sorted(top12, key=lambda x: (str(x[1]["paper"].get("front") or "9999-12-31"),
                                                 str(x[1]["report"]["report_date"])))
        if top12:
            st.html('<div class="ee-grid">' + "".join(paper_card(t, r, r["paper"], wn) for t, r in top12) + "</div>")
        else:
            empty("No names in the selected quintiles pass these filters.")

        # table
        tab_rows = []
        for t, r in names.items():
            p = r["paper"]
            f = p.get("features") or {}
            tr = p.get("trade") or {}
            tab_rows.append({"Ticker": t, "Report": (r.get("report") or {}).get("report_date"),
                             "Eligible": "yes" if p.get("eligible") else f"no: {p.get('reason', '')}",
                             "Quintile": p.get("quintile", "-"), "Score": p.get("score"),
                             **{paper_mod.FEATURES[k][1] + " " + paper_mod.FEATURES[k][0]: f.get(k) for k in paper_mod.FEATURES},
                             "Spread %": (p.get("straddle") or {}).get("spread_pct"),
                             "Fly EV $": tr.get("ev_fill"), "Fly max loss $": tr.get("max_loss")})
        st.dataframe(pd.DataFrame(tab_rows), hide_index=True, height=320,
                     column_config={"Score": st.column_config.NumberColumn(format="%.2f"),
                                    "Fly EV $": st.column_config.NumberColumn(format="$%.0f"),
                                    "Fly max loss $": st.column_config.NumberColumn(format="$%.0f")})

        # drilldown
        st.subheader("Drilldown")
        pick = st.selectbox("Ticker", [t for t, _ in shown] + [t for t in elig if t not in dict(shown)], key="paper_pick")
        if pick:
            r = elig[pick]
            p = r["paper"]
            from ui import charts
            a, b = st.columns([1, 1])
            with a:
                charts.show(charts.term(p.get("atm_front"), p.get("atm_next"), p.get("front"), p.get("next")), key="paper_term")
            with b:
                strad = p.get("straddle") or {}
                cost = p.get("costs") or {}
                st.markdown(f"**ATM straddle {p.get('strike')}**, bid {money(strad.get('bid'), dec=2)} / ask "
                            f"{money(strad.get('ask'), dec=2)}, mid {money(strad.get('mid'), dec=2)}")
                st.markdown(f"Spread cost per straddle: **half spread {money(cost.get('half'))}** "
                            f"({pct(cost.get('half_pct'))} of premium), **full spread {money(cost.get('full'))}** "
                            f"({pct(cost.get('full_pct'))}). The paper finds that selling every straddle loses money "
                            "after costs like these.")
                tr = p.get("trade")
                if tr:
                    st.markdown(f"**Iron butterfly** `{tr['legs']}`: credit {money(-tr['net_fill'])} at your fill, "
                                f"max loss {money(tr['max_loss'])}, EV at t+1 {money(tr['ev_fill'], True)}, "
                                f"P(profit) {tr['p_profit']:.0%}.")
                    pc1, pc2 = st.columns(2)
                    port = pc1.number_input("Portfolio $", 0.0, 1e8, float(s.portfolio_size or 0), 1000.0,
                                            help="Only used for this calculator; stays in your browser session.")
                    risk = pc2.slider("Risk per trade %", 0.5, 3.0, float(s.risk_pct), 0.25)
                    data.update_settings(portfolio_size=port, risk_pct=risk)
                    if port > 0:
                        n = paper_mod.max_contracts(tr["max_loss"], port, risk)
                        st.markdown(f"Max **{n} contract{'s' if n != 1 else ''}** keeps the worst case within "
                                    f"{risk:g}% (${port * risk / 100:,.0f}).")
                else:
                    st.caption("No iron butterfly priced (missing model, IV or strikes).")
            crush = hist[hist["ticker"] == pick] if len(hist) else hist
            if len(crush):
                st.dataframe(crush[["report_date", "entry_mid", "exit_mid", "y_mid"]], hide_index=True)
            else:
                st.caption("Crush history: none logged for this name yet. Live scans after 2:30 PM ET record the "
                           "straddle the day before and the day after each report.")

# ---------------------------------------------------------------- pass/fail table
with tabs[3]:
    rows = []
    for t, r in snap["tickers"].items():
        stt = rk["status"].get(t, {})
        best = max(r.get("trades") or [], key=lambda x: x.get("ev_per_risk") or -1e9, default=None)
        rows.append({"Ticker": t, "Company": r.get("company"),
                     "Report": (r.get("report") or {}).get("report_date"),
                     "Session": (r.get("report") or {}).get("assumed_session"),
                     "Tier": r.get("tier"), "Implied %": r.get("implied_abs_pct"), "Expected %": r.get("expected_abs_pct"),
                     "Ratio": r.get("ratio"), "Moves": r.get("n_moves"),
                     "IV Crush": stt.get("IV Crush", ""), "Big Move": stt.get("Big Move", ""),
                     "Best trade": best["structure"] if best else None,
                     "Best EV $": best.get("ev_fill") if best else None,
                     "Problem": r.get("error") or "; ".join(r.get("problems") or [])})
    st.caption("Every scanned name with its result at each gate. Click a header to sort.")
    st.dataframe(pd.DataFrame(rows), hide_index=True, height=520,
                 column_config={"Implied %": st.column_config.NumberColumn(format="%.1f"),
                                "Expected %": st.column_config.NumberColumn(format="%.1f"),
                                "Ratio": st.column_config.NumberColumn(format="%.2f"),
                                "Best EV $": st.column_config.NumberColumn(format="$%.0f")})
    deep_dive_buttons(sorted(snap["tickers"]), "all")

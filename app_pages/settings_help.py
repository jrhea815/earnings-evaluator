"""Settings & Help. Settings changed here apply to this browser session; download them as data/settings.json so the
scanner on your PC uses them too (the hosted app cannot write files that persist)."""
import json

import streamlit as st

from core.paper import FEATURES
from core.settings import Settings
from ui import data
from ui.theme import note

st.title("Settings & Help")
s = data.settings()
tab_s, tab_h = st.tabs(["Settings", "Help"])

GROUPS = {
    "Universe and history": [
        ("days_ahead", "Trading days of reports per scan (42 = about 2 months)", "int", 1, 42),
        ("min_market_cap", "Min market cap ($)", "float", 0.0, 1e12),
        ("min_price", "Min stock price ($)", "float", 0.0, 1000.0),
        ("max_tickers", "Max tickers per scan", "int", 10, 2000),
        ("lookback_years", "Years of past reports", "int", 2, 15),
        ("sameq_window_days", "Same quarter = within ± days of the date", "int", 10, 90),
    ],
    "Model": [
        ("min_moves", "Min past moves for a model", "int", 8, 40),
        ("criterion", "Model ranking criterion", "choice", ["AICc", "AIC", "BIC"], None),
        ("n_sims", "Simulations", "int", 5000, 100000),
        ("seed", "Random seed", "int", 0, 10**6),
        ("n_boot", "Bootstrap resamples", "int", 50, 2000),
    ],
    "Pricing and costs": [
        ("risk_free", "Risk-free rate", "float", 0.0, 0.15),
        ("fill_share", "Fill: share of the half-spread you give up", "float", 0.0, 1.0),
        ("commission", "Commission per contract per leg ($)", "float", 0.0, 5.0),
        ("strangle_mult", "Strangle / reverse condor inner strikes (× implied move)", "float", 0.2, 2.0),
        ("short_mult", "Condor / fly short strikes (× implied move)", "float", 0.3, 2.5),
        ("wing_mult", "Wide wings (× implied move)", "float", 0.5, 4.0),
    ],
    "Gates and labels": [
        ("cheap_ratio", "Cheap below (implied ÷ expected)", "float", 0.3, 1.0),
        ("rich_ratio", "Rich above (implied ÷ expected)", "float", 1.0, 3.0),
        ("big_move_min_p_exceed", "Big Move: min P(move beats implied)", "float", 0.0, 1.0),
        ("up_lean", "Directional spread if P(up) at least", "float", 0.5, 0.9),
        ("down_lean", "…or at most", "float", 0.1, 0.5),
        ("good_max_spread", "Good liquidity: ATM spread ≤ %", "float", 1.0, 50.0),
        ("thin_max_spread", "Thin liquidity: ATM spread ≤ %", "float", 1.0, 80.0),
        ("min_atm_oi", "Min ATM open interest", "int", 0, 100000),
        ("show_untradeable", "Show Untradeable names", "bool", None, None),
        ("max_cards", "Cards per tab", "int", 1, 20),
    ],
    "Paper screener": [
        ("paper_min_price", "Min price ($)", "float", 0.0, 100.0),
        ("paper_min_market_cap", "Min market cap ($)", "float", 0.0, 1e11),
        ("paper_min_days", "Front expiry at least N days after the report", "int", 1, 30),
        ("paper_max_days", "…and at most", "int", 10, 90),
        ("paper_max_spread_pct", "Max straddle spread %", "float", 1.0, 60.0),
        ("iv_watch_days", "Trading days ahead whose IV is logged", "int", 1, 20),
    ],
    "Before & after earnings": [
        ("timing_on", "Run the before/after-earnings pass in each calendar scan", "bool", None, None),
        ("timing_window_days", "Window in sessions (before and after)", "int", 5, 30),
        ("timing_max_pre", "Max upcoming names", "int", 10, 300),
        ("timing_max_post", "Max names that just reported", "int", 10, 300),
        ("pre_entry_days", "Buy the straddle N sessions before the report", "int", 1, 10),
        ("pre_max_spread_pct", "Max straddle spread %", "float", 1.0, 60.0),
        ("pre_min_features", "Characteristics needed (of 6)", "int", 1, 6),
    ],
    "Options chain and activity": [
        ("chain_range_pct", "Strike range ± %", "float", 1.0, 60.0),
        ("activity_expiries", "Expiries scanned for unusual activity", "int", 1, 12),
        ("activity_min_volume", "Unusual: min volume", "int", 0, 100000),
        ("activity_vol_oi", "Unusual: min volume ÷ OI", "float", 0.0, 20.0),
        ("activity_min_premium", "Unusual: min premium ($)", "float", 0.0, 1e7),
        ("activity_top_n", "Unusual: rows shown", "int", 5, 100),
    ],
    "Direction model": [
        ("ml_directional", "Let the direction model add debit spreads (only if it beat the baseline)", "bool", None, None),
    ],
}

with tab_s:
    st.caption("Changes apply right away in this session. Strikes, models and the universe only change with a new "
               "scan, so download the file and put it at data/settings.json on the PC that runs the scanner.")
    new = s.to_dict()
    for group, fields in GROUPS.items():
        with st.expander(group, expanded=group == "Gates and labels"):
            cols = st.columns(2)
            for i, (key, label, kind, lo, hi) in enumerate(fields):
                with cols[i % 2]:
                    v = new[key]
                    if kind == "bool":
                        new[key] = st.toggle(label, bool(v), key=f"set_{key}")
                    elif kind == "choice":
                        new[key] = st.selectbox(label, lo, index=lo.index(v) if v in lo else 0, key=f"set_{key}")
                    elif kind == "int":
                        new[key] = int(st.number_input(label, int(lo), int(hi), int(v), key=f"set_{key}"))
                    else:
                        new[key] = float(st.number_input(label, float(lo), float(hi), float(v), format="%g",
                                                         key=f"set_{key}"))
    if new["ml_directional"]:
        rep = ((data.load_snapshot()[0] or {}).get("meta") or {}).get("direction_report") or {}
        if not rep.get("passes"):
            note("The saved direction model did not beat the baseline in walk-forward testing, so this switch does "
                 "nothing until a retrained model passes.")
    if new["thin_max_spread"] < new["good_max_spread"]:
        note("Thin spread limit is below the Good limit; Thin will be empty.")
    if new["down_lean"] >= new["up_lean"]:
        note("The down-lean limit must be below the up-lean limit.")
    st.session_state["settings"] = new
    st.markdown("**Paper heuristic weights**: edit them on Today's Setups → Short Straddle (paper). Current: "
                + ", ".join(f"{FEATURES[k][1]} {w:g}" for k, w in new["paper_weights"].items()))
    a, b = st.columns(2)
    a.download_button("Download settings.json", json.dumps(new, indent=1), "settings.json", "application/json",
                      width="stretch")
    if b.button("Reset everything to defaults", width="stretch"):
        st.session_state["settings"] = Settings().to_dict()
        for k in list(st.session_state):
            if str(k).startswith(("set_", "w_", "s_")):
                del st.session_state[k]
        st.rerun()

with tab_h:
    st.markdown("""
### What this does
Within a minute of opening, see which upcoming earnings reports offer an options trade:
- **IV Crush**: options price in a bigger move than this stock usually makes. Sell premium, always with defined risk
  (iron condors, iron butterflies).
- **Big Move**: options price in a smaller move than usual. Buy premium (straddle, strangle, reverse iron condor).

It never places orders. "No good setups today" is a correct answer; filters are never loosened to fill the page.

### How a card is made
1. **Implied move.** Our IV from each option's bid/ask mid (Black-Scholes; Yahoo's IV field is never used for pricing).
   The event's share is isolated from normal volatility using the two expiries around the report:
   `base_var = (σ2²T2 − σ1²T1)/(T2 − T1)`, `event_var = (σ1² − base_var)·T1`, implied move = `√event_var · √(2/π)`.
   If that fails: 60-day realized vol excluding past reactions, then straddle ÷ price. The method is always shown.
2. **Expected move.** Past reactions (last close before the news to the close of the first session after it, up to
   8 years) are fit with seven distributions by maximum likelihood, ranked by AICc, blended by weight, and sampled
   20,000 times from a fixed seed. Fewer than 8 past moves: no model.
3. **Ratio.** Implied ÷ expected. Below 0.8 cheap, above 1.2 rich (adjustable). The plain same-quarter average is
   shown too, and disagreement is flagged.
4. **Trade value.** Each structure is valued at the close after the report, once the event volatility has left
   the options, at your assumed fill (mid minus half of the half-spread), with commissions both ways.
5. **Gates, then sort.** No composite score: every name must pass every gate, and the best survivors by EV ÷ max loss are shown, nearest option expiration first by default (sidebar: Order cards by). Each card shows its EV ÷ risk rank. A scan looks at most 42 trading days (about 2 months) ahead.

### Things to know
- **American vs European.** US equity options are American; Black-Scholes treats them as European. Early exercise
  matters little for short-dated options around earnings, but deep in-the-money puts and dividend dates can differ.
- **The exit is theoretical.** The P&L at the next close uses model prices for the remaining options, not real
  quotes, and assumes you get out at a fair price. Real exits cross a spread, so EV is a little flattered.
- **Quotes go stale.** After hours and on weekends bid/ask quotes are missing or old. Those scans are labeled
  indicative and never logged. Stale legs are shown and never ranked.
- **Report dates and times can be wrong.** When sources disagree the card says so. Unknown past report times use
  the ticker's usual session, else the session with the bigger volume jump.
- **"Past wins X/Y" is a replay**, today's trade on past moves, not a backtest: historical option prices are not
  available here.
- **Direction model.** Trained on about 19,000 past reactions and tested year by year on unseen data, it did not
  beat simply guessing from how often each outcome happens. It is shown for reference only.
- **Short Straddle (paper)** follows Gallardo Loya (SSRN 6522038) with a transparent heuristic, not the paper's
  fitted model, and always suggests the defined-risk iron butterfly instead of a naked straddle.
- **Before & After Earnings** has two research screens. The pre-earnings straddle follows Gao, Xing & Zhang (2018,
  JFQA): buy 3 sessions before the report, sell at the last close before the news. The HV − IV tag follows Chung &
  Louis (2017, J. Empirical Finance). Both are labeled heuristics built from abstracts, and other studies dispute the
  HV − IV effect. Live 3 PM scans log real pre-earnings straddle quotes as a forward test.
- **Money vs. Mood** is context. Post tone is a weak, noisy signal.

### Glossary
- **EV at fill**: average P&L per contract across simulated moves, at your fill, after costs.
- **EV range**: 5th to 95th percentile of EV over 200 bootstrap resamples. If it crosses zero the card says "edge uncertain".
- **Max loss**: worst case per contract at expiry, including commissions.
- **Liquidity tier**: Good (ATM spread ≤ 10% and OI ≥ 100), Thin (spread ≤ 25%), else Untradeable (hidden by default).
- **Kink**: front-month ATM IV ÷ next-month ATM IV − 1.

### Data sources
Yahoo Finance by default (quotes, chains, earnings dates, estimates, news). Tradier for options and prices when a
`TRADIER_TOKEN` secret is set (Tradier's market data is meant for its brokerage customers). Nasdaq's calendar when
reachable. StockTwits public stream. Reddit with your own app keys (`REDDIT_CLIENT_ID`, `REDDIT_CLIENT_SECRET`).
Secrets go in `.streamlit/secrets.toml` locally or in the Streamlit Cloud secrets box, never in the repo.

*Research tool, not financial advice.*
""")

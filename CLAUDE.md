# Earnings Evaluator: rules for future sessions

Personal research tool. It never places orders. "No good setups today" is a correct result: never loosen filters to fill a table.

## Code layout
- `core/`, `providers/`, `scanner/`: plain Python, **no Streamlit imports**. All logic lives here and is tested.
- `app_pages/`, `ui/`, `streamlit_app.py`: display only.
- Run tests with `.venv\Scripts\python -m pytest`. Tests never touch the network (blocked in `tests/conftest.py`).

## Data rules
- Never invent market data. Mock data lives in `tests/` only. If a source fails, the app says so.
- IV is always computed from the bid/ask mid with Black-Scholes; Yahoo's IV field is not used for pricing.
- Missing bid or ask = stale: show the contract, mark it stale, never rank a trade that uses it.
- Unknown past report times: use the ticker's usual session, else the session with higher volume vs its 20-day average. Never take the bigger of the two moves. Record the method.
- Trading days and reaction sessions come from the NYSE exchange calendar (holidays, early closes).

## Math rules
- Implied earnings move is isolated from base volatility (term structure -> realized vol -> straddle/price fallback), and the method is always shown next to the raw straddle move.
- Expected move: 7 models by MLE, ranked by AICc (AIC/BIC selectable), weight-blended, 20,000 sims from a fixed seed. Under 8 past moves: no model, "not enough history".
- Trades are valued at the reaction close after the IV crush. Rank on EV at the assumed fill (not mid), divided by max loss. Commissions both ways.
- Defined risk only: never a naked short option.
- Gates, not a composite score. Show how many names each gate removed.

## Short-straddle screener (Gallardo Loya, SSRN 6522038)
- Scored as in the paper (eight t-1 features, quintiles), but the suggested trade is always the defined-risk iron
  butterfly. Never a naked short straddle (user decision, Dec 2026).
- No historical option prices exist here, so the ranking is a transparent heuristic labeled "paper heuristic, not
  fitted", weights and directions editable in Settings. It lives in its own tab and never changes the main ranking.
- Live late-session scans log the features and real straddle quotes at t-1 and t+1 for every eligible name
  (`data/straddle_log.csv`, `data/iv_history.csv`). A fitted model may replace the heuristic only once that log is
  large enough and passes a walk-forward test.

## Before & After Earnings (Gao-Xing-Zhang 2018; Chung-Louis 2017)
- Built from abstracts only (full texts paywalled). Pre-earnings long ATM straddle: buy at the close 3 sessions before
  the report, sell at the last close before the news; never held through the report. HV-IV with a BEFORE/AFTER tag
  is shown as a tag, with the conflicting evidence next to it, never as a signal.
- Labeled "paper heuristic, not fitted"; own page; never changes the main ranking. A post-earnings rich-vol idea is
  shown only as a defined-risk structure.
- A light pass in the scanner (`core/timing.py`, no model fits). Live 3 PM scans log real straddle quotes at entry and
  exit (`data/pre_straddle_log.csv`); a fitted rule may replace the heuristic only after that log passes a
  walk-forward test.

## Direction model
- UP / DOWN / FLAT (inside +/-0.5x the stock's own average past move), gradient-boosted trees on historical stock
  reactions, walk-forward tested against class frequencies (`python -m scanner.train_direction`).
- Display-only unless the walk-forward test beats the baseline; even then it adds debit spreads only when the user
  turns `ml_directional` on. Features use only data available before each report.

## Action plans
- The action plan is rules applied to the model's numbers (price bands, exit rules, schedule, chart levels as
  context). Never phrase it as advice. Always show the overnight-gap note: stops do not cap gap losses.
- No trade tracker: it was removed so nothing depends on the user's PC (user decision, Dec 2026).

## Hosting rules
- Nothing has to run on the user's PC. The scan runs when the user presses **Run scan now** in the app (a background
  `python -m scanner.run`), never on page load. A PC (`scan.bat`) still works for anyone who wants scheduled scans.
- On Streamlit Cloud the button's scan writes to a scratch folder, not the repo checkout, then commits its `data/`
  files to GitHub in one commit (`scanner/publish.py`, `GITHUB_TOKEN` + `GITHUB_REPO` secrets). Without those
  secrets the results last only until the app restarts, and the app says so.
- The scorecard and logs live in committed `data/` and are written by the scanner only. Scans outside market hours
  are "indicative" and not logged.
- Secrets (`TRADIER_TOKEN`, `GITHUB_TOKEN`, Reddit keys) live in `.streamlit/secrets.toml` or Cloud secrets, never in
  the repo or in chat.

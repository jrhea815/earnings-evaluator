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

## Hosting rules
- The scan (`python -m scanner.run`) runs on the user's PC and writes `data/`. The web app only reads snapshots; it never scans on page load.
- The scorecard log lives in committed `data/` and is written by the scanner only. Scans outside market hours are "indicative" and not logged.
- Secrets (`TRADIER_TOKEN`, Reddit keys) live in `.streamlit/secrets.toml`, never in the repo or in chat.

# Earnings Evaluator (simple version): rules for future sessions

Personal research tool. One page: the best-value options trades for upcoming earnings, each with an exit plan.
It never places orders. "No trades today" is a correct result: never loosen a rule to fill the page.
This file follows the simple-version spec (branch `simplify`, Dec 2026), which replaced the earlier multi-page app.

## Code layout
- `config.py`: every threshold. `core/`, `providers/`, `scanner/`: plain Python, **no Streamlit imports**, all tested.
- `streamlit_app.py` and `ui/`: display only. One page: no tabs or extra pages. The sidebar holds only filters
  (trade size, trade type); a line above the cards names the active filters, since phones hide the sidebar.
- Run tests with `.venv\Scripts\python -m pytest`. Tests never touch the network (blocked in `tests/conftest.py`).
  Made-up data lives in `tests/` only.

## A trade appears only if both rules pass
1. **Positive EV** after realistic fills and commissions, in and out.
2. **The chart supports that specific trade.** The chart only passes or fails; it never changes EV or probabilities.

## Data rules
- Never invent market data. If a source fails, the page says so.
- IV from bid/ask mids with Black-Scholes; Yahoo's IV field is not used. Every leg needs a live bid and ask, never a
  last-trade price.
- Past reaction = last close before the news to the close of the first session after it, 8 years back. Unknown
  report times: the ticker's usual session, else the candidate session with higher volume vs its 20-day average.
  Never the larger move.
- Skip a ticker with fewer than 8 past moves, or whose upcoming report date or session is unconfirmed or disputed.
- NYSE calendar for holidays and half days; on a half day every exit-plan clock time moves earlier to fit.

## Math rules (`core/event_vol.py`, `core/models.py`, `core/evaluate.py`)
- Implied move from T1/T2 term structure; fallback base = 60-day realized vol excluding past reactions; else skip
  (no straddle/price fallback).
- 7 models by MLE, AICc weights, 20,000 sims from a fixed seed; this quarter's own scale only if AICc prefers it.
- Value every simulated move at the reaction close after the IV crush. Fills: mid worsened by 50% of each leg's
  half-spread entering AND exiting (exit spreads = entry spreads in dollars). $0.65 per contract per leg each way.
- Gate EV > 0. 200 resamples of past moves (each redoes the same-quarter test and uses the scale it supports, like the sims); an EV range that includes zero or sits below it (bottom <= 0) = "Thin edge", ranked below every card
  without it. Then EV / max loss. Max 5 cards, best first, one per ticker.
- Trade sizes (`SIZE_BUCKETS` in `config.py`, by one contract set's max loss): Micro to $150, Small $150-600, Mid
  $600-1,500, Large $1,500+. Each ticker keeps its best passing structure of every size and type (the snapshot's
  `pool`); the sidebar filters by size and type, then shows the best per ticker, max 5. In play follows the same
  filters. Filters never loosen a rule. picks.csv logs the whole pool (every trade that passed both rules).
- Structures: iron condor (2+ wing widths) when implied/expected > 1.2; long straddle/strangle when < 0.8; call debit
  spread when P(up) >= 60%; put debit spread when <= 40%. Never a naked short option.
- Liquidity: ATM spread <= 25% of mid and OI >= 100. Above 10%: "Wide spreads: use a limit order".
- The scan may enter days before the report, so EV also carries the ordinary drift until the last close before the
  news (`pre_sd`), and the post-crush time left is measured from the reaction date to expiry.

## Chart rules (`core/chart.py`)
- Trend up: close > 50 SMA > 200 SMA and the 50 SMA above its value 20 sessions ago; down mirrors; else sideways.
- Levels: 50/100/200 SMAs and 12-month swing highs/lows (5 bars either side), grouped within 0.5 ATR(14).
- Hard: the 200 SMA; a 50/100 SMA tested 2+ times in 6 months; a swing group with 3+ touches; two different kinds of
  level within 0.5 ATR. Breakevens for chart checks are at the reaction close after the crush.

## Exit plans (`core/exitplan.py`)
- Every card gets a complete plan before entry with real dates, ET times, option and stock prices, from the same
  pricing model and chart levels. Rules applied to numbers, never advice, never vague.
- Take profit: condor 50% of credit, debit spread 60% of max profit, straddle/strangle 50% of debit, capped at 80% of
  the best reaction-close P&L within the 5th-95th percentile of sims. Placed 9:45, check 11:00, out 3:45 PM.
- "No movement" (under half the implied move at 11:00): get out of debit spreads and straddles; take the win on condors.
- Bounce holds (debit spreads only) need all four: hard level named and inside the 5-95% band; two 30-min closes
  confirming; gain >= 1.5x loss at the next close; a full session before expiration day. Otherwise "Don't hold this
  one" with the reason. Condors are held only while a hard level stands, within the reaction day.
- Every card also gets an entry plan (`core/explain.py`): after 10:00 AM until enter-by, one package order, start at
  the mid and step $0.05 every 3 minutes toward the card's price, never past it; unfilled by enter-by = no trade.
- Every card: the overnight-gap line. When a hold is allowed: "EV assumes the reaction-day exit...".

## In play
- Once a card's enter-by passes, it is frozen as the last scan before that showed it and kept until its last exit
  (`core/inplay.py`). Never recalculated or dropped early.

## Data and hosting
- `python -m scanner.run` scans the next 5 trading days (max 42 in `config.py`) and writes a timestamped snapshot to
  `data/`. The page only reads snapshots (Yahoo often blocks Streamlit Cloud).
- GitHub Actions (`.github/workflows/scan.yml`) runs the scan weekdays 10:30 AM and 3:00 PM ET and commits `data/`
  only. GitHub starts scheduled runs late, so cron fires every 15 min through the session and `scanner/slot.py`
  scans when today's latest slot has started, the market is still open and no scan has happened since the slot
  (late runs catch up before the close; never after it). The page's Refresh scan button starts the workflow
  (`core/github_scan.py`; secrets `GITHUB_TOKEN`, fine-grained, Actions: Read and write, and `GITHUB_REPO`).
  `scan.bat` does the same from a
  PC; use one or the other. A scheduled scan counts as due up to `scan_minutes` (60) after its slot.
- A snapshot older than the last scheduled scan shows "Stale: don't trade from this". Scans outside market hours
  are "Indicative" and not logged. Shown trades, quotes and exit plans are appended to `data/picks.csv`.
- Throttle, retry with backoff; one bad ticker never stops a scan.
- Secrets (`TRADIER_TOKEN`) live in `.streamlit/secrets.toml` or Cloud secrets, never in the repo or in chat.

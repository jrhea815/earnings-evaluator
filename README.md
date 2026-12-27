# Earnings Evaluator

A personal research tool that shows, within a minute of opening, which upcoming earnings reports offer an options
trade:

- **IV Crush**: options price in a bigger move than the stock usually makes. Sell premium, always with defined risk.
- **Big Move**: options price in a smaller move than usual. Buy premium.

It never places orders. "No good setups today" is a correct result; the filters are never loosened to fill a page.
Research tool, not financial advice.

## How it fits together

```
your PC (Task Scheduler)                     GitHub (private repo)            Streamlit Community Cloud
scan.bat -> python -m scanner.run  --push-->  data/ snapshots, logs   --read-->  streamlit_app.py (read-only)
```

- The **scanner** runs on your PC, pulls quotes, does all the math, and writes a snapshot to `data/`.
- `scan.bat` commits and pushes **only `data/`**. The hosted app reads the newest snapshot; it never scans on load.
- The **scorecard**, paper-screener logs and your **trades** live in `data/` and are written on your PC (by the scanner,
  or by the app when it runs locally). Files written by the hosted app do not persist, so it is read-only for them.

## Run it locally

```powershell
cd C:\path\to\earnings-evaluator
uv venv .venv --python 3.12      # or: python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt -r requirements-dev.txt
.venv\Scripts\python -m scanner.run            # scan the next 3 trading days of reports
.venv\Scripts\python -m streamlit run streamlit_app.py
```

Each calendar scan also runs a light before/after-earnings pass (reports 3 to 18 sessions ahead, and names that
reported in the last 15 sessions) for the Before & After Earnings page. It adds a few minutes; skip it with
`--no-timing` or turn it off in Settings.

Useful scanner options: `--start 2027-01-12 --days 4` (look ahead), `--tickers JPM,DAL` (specific names),
`--max 50`, `--no-log`. Tests: `.venv\Scripts\python -m pytest` (no network).

One-off builds (also refreshed weekly by `scan.bat`):

```powershell
.venv\Scripts\python -m scanner.train_direction   # direction model + walk-forward test (30-60 min first time)
.venv\Scripts\python -m scanner.peers             # sector P/E peer table (5-10 min)
```

## Schedule the scan (Windows Task Scheduler)

Scan on weekdays mid-morning and again in the last hour of trading. The 3:00 PM run matters most: only live scans
at or after 2:30 PM ET log straddle quotes for the paper screener, and the scorecard settles on reaction-day quotes.
Times below are **US Eastern**; if your PC uses another time zone, convert them (for example 7:30 AM and 12:00 PM
Pacific). Scans outside market hours still run but are labeled indicative and never logged.

1. Open **Task Scheduler** → **Create Task…** (not "Basic Task").
2. **General**: name it `Earnings Evaluator scan`; choose "Run only when user is logged on" (git needs your login).
3. **Triggers** → **New…**: Weekly, Monday to Friday, start **10:30 AM**. Add a second trigger at **3:00 PM**.
4. **Actions** → **New…**: Program `C:\path\to\earnings-evaluator\scan.bat`, Start in `C:\path\to\earnings-evaluator`.
5. **Conditions**: untick "Start the task only if the computer is on AC power" on a laptop.
6. **Settings**: tick "Run task as soon as possible after a scheduled start is missed".

Or from PowerShell (adjust the path):

```powershell
schtasks /Create /TN "Earnings Evaluator 1030" /TR "C:\path\to\earnings-evaluator\scan.bat" /SC WEEKLY /D MON,TUE,WED,THU,FRI /ST 10:30
schtasks /Create /TN "Earnings Evaluator 1500" /TR "C:\path\to\earnings-evaluator\scan.bat" /SC WEEKLY /D MON,TUE,WED,THU,FRI /ST 15:00
```

Each run appends to `scan.log` (not committed). On early-close days (1:00 PM ET) the 3:00 PM run is indicative.

## Deploy on Streamlit Community Cloud

1. Go to **share.streamlit.io** and sign in with GitHub.
2. Private repo access: click your GitHub username (upper left) → **Settings** → **Linked accounts** → under
   *Source control* click **Connect here** → **Authorize streamlit**.
3. **Create app** (upper right) → **Yup, I have an app**.
4. Repository `<you>/earnings-evaluator`, Branch `main`, Main file path `streamlit_app.py`. Optionally pick an app URL.
5. **Advanced settings**: Python **3.12**. Paste secrets (TOML, see below) if you use Tradier or Reddit. **Save**.
6. **Deploy**. The first build installs `requirements.txt` and takes a few minutes.
7. A private repo makes a private app (only you). To let someone else view it: **Share** (upper right) → enter an
   email → **Invite**. Free accounts get one private app.
8. Every push from `scan.bat` updates `data/`; the app picks up the new snapshot automatically.

Edit secrets later: workspace → the ⋮ menu next to the app → **Settings** → **Secrets** → **Save**.

## Secrets

Locally in `.streamlit/secrets.toml` (git-ignored); on Cloud in the Secrets box. Never in the repo, never in chat.
See `.streamlit/secrets.toml.example`.

| Key | What it turns on |
| --- | --- |
| `TRADIER_TOKEN` | Options and prices from Tradier instead of Yahoo (we still compute IV ourselves). |
| `TRADIER_SANDBOX` | Defaults to `"true"` (Tradier's delayed sandbox). Set `"false"` for a production token. |
| `REDDIT_CLIENT_ID`, `REDDIT_CLIENT_SECRET` | Reddit posts on Money vs. Mood. Reddit blocks anonymous requests; create a free "script" app at reddit.com/prefs/apps. |

**Tradier licensing:** Tradier's market data is intended for its brokerage account holders. Check your agreement
before using it for this tool.

## Data sources and limits

- Yahoo Finance (default): quotes, chains, earnings dates and times, estimates, news. Unofficial; it can be slow,
  rate-limited or wrong, and the app says so when it fails.
- Nasdaq earnings calendar when reachable (it was blocked from the development PC; Yahoo's calendar is the fallback).
- StockTwits public stream. Reddit with your own keys.
- No historical option prices: "past wins X/Y" is a replay of today's trade on past moves, not a backtest.

## Repo size

Each full scan writes a ~150 KB gzipped snapshot; only the newest 15 are kept on disk, but git history keeps every
pushed version: roughly 1 MB per scan day at two scans a day, so a few hundred MB a year. If it grows too large,
squash old `data/` history or move snapshots to a release asset.

## Project layout

- `core/`, `providers/`, `scanner/`: plain Python, no Streamlit; all logic and tests live here.
- `app_pages/`, `ui/`, `streamlit_app.py`: display only.
- `data/`: snapshots, scorecard, paper logs, trades, model report, peer table (written on your PC).
- `CLAUDE.md`: the rules this project follows (data, math, hosting).

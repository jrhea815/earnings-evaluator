# Earnings Evaluator

One page that shows the best-value options trades for upcoming earnings reports, each with a plan for getting out.
A trade appears only if **both** are true:

1. It has positive expected value after realistic fills (50% of the spread, entering and exiting) and commissions.
2. The daily chart supports that specific trade.

It's a personal research tool. It never places orders, and "No trades today" is a correct result: the rules are
never loosened to fill the page. Research tool, not financial advice.

## How it fits together

```
GitHub Actions (weekdays 10:30 AM and 3:00 PM ET)   or   your PC (scan.bat + Task Scheduler)
  python -m scanner.run -> data/snapshots/*.json.gz, data/latest.json, data/picks.csv -> commit data/ and push
GitHub (private repo) -> Streamlit Community Cloud redeploys -> the page reads the newest snapshot
```

The page never fetches market data: Yahoo often blocks requests from Streamlit Cloud, so scans run elsewhere. If the newest snapshot is older than the last scheduled scan, the page shows **"Stale: don't trade from
this"**. Scans outside market hours are labeled **Indicative** and nothing from them is logged.

## Run it locally

```powershell
uv venv .venv --python 3.12
uv pip install -r requirements-dev.txt --python .venv\Scripts\python.exe
.venv\Scripts\python -m pytest
.venv\Scripts\python -m scanner.run
.venv\Scripts\python -m streamlit run streamlit_app.py
```

Scanner options:

```powershell
.venv\Scripts\python -m scanner.run --days 10 --max 100   # 10 trading days of reports (max 42), 100 names
.venv\Scripts\python -m scanner.run --start 2027-01-12    # a later window (indicative)
.venv\Scripts\python -m scanner.run --tickers NKE,FDX     # specific names
```

The scan prints every card as text and how many names each rule removed. Thresholds live in `config.py`.

## Scheduled scans on GitHub (no PC needed)

`.github/workflows/scan.yml` runs the scan on GitHub's servers on weekdays at 10:30 AM and 3:00 PM ET and commits
`data/`. Nothing to install. Notes:

- GitHub often starts scheduled runs late, by hours at times. So the workflow fires every 15 minutes through the
  trading day, and `scanner/slot.py` scans only when today's latest slot has started, the market is still open and
  no scan has happened since the slot. A late start still scans before the close; after the close it never does.
  Runs with nothing due stop after about 20 seconds (roughly 600 of the 2,000 free Actions minutes a month for a
  private repo). The page allows an hour after each slot before showing "Stale".
- Run it by hand: repo → **Actions** → **Scan** → **Run workflow**. Closed-market runs are labeled Indicative.
- If Yahoo blocks GitHub's servers, the run's log and the page's "Data problems" line say so. A Tradier token added
  as a repo secret (**Settings** → **Secrets and variables** → **Actions** → `TRADIER_TOKEN`, and `TRADIER_SANDBOX`)
  switches quotes to Tradier.
- Private repos get 2,000 free Actions minutes a month; two scans a day use roughly 200 to 300.
- Use GitHub or the PC, not both: delete the Task Scheduler tasks if you switch.

## Refresh scan button

The page's **Refresh scan** button starts the same GitHub scan right away (about 5 minutes; the page updates when
it lands). To turn it on:

1. github.com → your picture → **Settings** → **Developer settings** → **Personal access tokens** →
   **Fine-grained tokens** → **Generate new token**.
2. Name it `earnings-evaluator refresh`, pick an expiration, **Only select repositories** → `earnings-evaluator`.
3. **Permissions** → **Repository permissions** → **Actions**: **Read and write**. Nothing else. **Generate token**
   and copy it.
4. share.streamlit.io → your app → **⋮** → **Settings** → **Secrets**, paste and **Save**:

   ```toml
   GITHUB_TOKEN = "github_pat_..."
   GITHUB_REPO = "jrhea815/earnings-evaluator"
   ```

The token can only start and read workflow runs on this repo. Never put it in the repo or paste it anywhere else.

## Scheduled scans on a PC (Windows Task Scheduler)

Times are **US Eastern** (convert them if your PC uses another time zone). The 3:00 PM scan is the one that freezes
a card under "In play" once its 3:45 PM enter-by passes.

1. Open **Task Scheduler** → **Create Task…** (not "Basic Task").
2. **General**: name it `Earnings Evaluator scan`; choose "Run only when user is logged on" (git needs your login).
3. **Triggers** → **New…**: Weekly, Monday to Friday, start **10:30 AM**. Add a second trigger at **3:00 PM**.
4. **Actions** → **New…**: Program `C:\path\to\earnings-evaluator\scan.bat`, Start in `C:\path\to\earnings-evaluator`.
5. **Conditions**: untick "Start the task only if the computer is on AC power" on a laptop. Tick "Wake the computer
   to run this task" if it sleeps.
6. **Settings**: tick "Run task as soon as possible after a scheduled start is missed".

Or from PowerShell (adjust the path):

```powershell
schtasks /Create /TN "Earnings Evaluator 1030" /TR "C:\path\to\earnings-evaluator\scan.bat" /SC WEEKLY /D MON,TUE,WED,THU,FRI /ST 10:30
schtasks /Create /TN "Earnings Evaluator 1500" /TR "C:\path\to\earnings-evaluator\scan.bat" /SC WEEKLY /D MON,TUE,WED,THU,FRI /ST 15:00
```

`scan.bat` runs the scan, then commits and pushes `data/` only. Each run appends to `scan.log` (not committed).
Holidays need nothing special: the scan runs, finds the market closed, and labels itself Indicative. On half days
the 3:00 PM run is after the 1:00 PM close and is Indicative too.

## Deploy on Streamlit Community Cloud

1. Sign in at https://share.streamlit.io with GitHub, and allow access to private repos (Settings → Linked accounts).
2. **Create app** → "Deploy a public app from GitHub" → repo `jrhea815/earnings-evaluator`, branch `main`, main file
   `streamlit_app.py`.
3. **Advanced settings**: Python **3.12**. No secrets are needed: the page only reads committed snapshots.
4. **Deploy**. Every push of `data/` from `scan.bat` updates the page; the app picks up code changes without a reboot.

A private repo makes a private app; share it from the app's **Share** button with your own email.

## Secrets

On Streamlit Cloud, only for the Refresh button: `GITHUB_TOKEN` and `GITHUB_REPO` (above). Optional, on your PC only, in `.streamlit/secrets.toml` (git-ignored; see
`.streamlit/secrets.toml.example`): `TRADIER_TOKEN` (and `TRADIER_SANDBOX`) to scan with Tradier quotes instead of
Yahoo. Never commit real values or paste them anywhere else.

## Data sources and limits

- Yahoo Finance: quotes, chains, prices, earnings dates and times. Unofficial; it can be slow, rate-limited or
  wrong, and the page says so when it fails.
- Nasdaq's earnings calendar when reachable; Yahoo's calendar is the fallback. A report whose date or time is
  unconfirmed or disputed between sources is skipped.
- IV comes from bid/ask mids with Black-Scholes, never Yahoo's IV field. Weekend and overnight quotes are often stale,
  which is why closed-market scans are Indicative.
- No historical option prices: the EV range resamples the stock's own past moves through today's trade. It is not a
  backtest. `data/picks.csv` records every shown trade, its quotes and its exit plan, and later scans add the stock's
  actual reaction-day close, so results can be checked.

## Project layout

- `config.py`: every threshold.
- `core/`, `providers/`, `scanner/`: plain Python, no Streamlit; all logic and tests live here.
  - `core/pipeline.py`: one ticker through every rule. `core/evaluate.py`: EV with fills both ways.
    `core/chart.py`: chart rules. `core/exitplan.py`: exit plans. `core/inplay.py`: frozen cards.
- `streamlit_app.py`, `ui/`: the page, display only.
- `data/`: snapshots and `picks.csv`, written by the scanner only.
- `CLAUDE.md`: the rules this project follows.

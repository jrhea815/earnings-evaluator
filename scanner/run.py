"""Full scan: earnings calendar -> every ticker through core.analyze -> gates -> snapshot in data/.

    python -m scanner.run                     # next 3 trading days from today
    python -m scanner.run --start 2027-01-12 --days 4
    python -m scanner.run --tickers NKE,FDX   # specific names (report date from Yahoo's calendar)

Outside market hours the snapshot is labeled "indicative" and nothing is logged to the scorecard.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import pandas as pd

from core import scorecard, snapshot
from core import trading_calendar as tc
from core.analyze import analyze_ticker, runup
from core.ranking import MODES, rank
from core.settings import Settings
from providers import DataError, get_provider
from providers.nasdaq import calendar_day

SETTINGS_FILE = snapshot.DATA_DIR / "settings.json"


def load_settings() -> Settings:
    """Scanner settings: defaults, overridden by data/settings.json when present."""
    try:
        return Settings.from_dict(json.loads(SETTINGS_FILE.read_text(encoding="utf-8")))
    except (FileNotFoundError, ValueError):
        return Settings()


def build_calendar(days, s: Settings, log) -> tuple[list[dict], dict, list[str]]:
    rows, sources, problems = [], {}, []
    for d in days:
        got, src, probs = calendar_day(d.date(), s.min_market_cap)
        problems += probs
        sources[str(d.date())] = src
        for r in got:
            r["source"] = src
        rows += got
        log(f"  {d:%a %Y-%m-%d}: {len(got)} companies ({src})")
    cal = pd.DataFrame(rows)
    if cal.empty:
        return [], sources, problems
    cal = cal[cal["ticker"].str.fullmatch(r"[A-Z][A-Z\-]{0,5}")].drop_duplicates("ticker")
    otc = cal["ticker"].str.fullmatch(r"[A-Z]{4}F")           # OTC foreign ordinaries (Yahoo's calendar lists them)
    if otc.any():
        log(f"  dropped {int(otc.sum())} OTC foreign listings")
    cal = cal[~otc]
    cal = cal[pd.to_numeric(cal["market_cap"], errors="coerce") >= s.min_market_cap]
    cal = cal.sort_values("market_cap", ascending=False).head(s.max_tickers)
    return cal.to_dict("records"), sources, problems


def tickers_calendar(tickers: list[str], provider, log) -> tuple[list[dict], list[str]]:
    rows, problems = [], []
    for t in tickers:
        try:
            nx = provider.next_earnings(t)
            if nx.get("date") is None:
                raise DataError("no upcoming date")
            rows.append({"ticker": t, "company": "", "report_date": nx["date"].date(), "when": "unknown",
                         "market_cap": float("nan"), "source": "Yahoo (ticker)"})
        except DataError as e:
            problems.append(f"{t}: {e}")
            log(f"  {t}: no upcoming report date ({e})")
    return rows, problems


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Earnings Evaluator scan")
    ap.add_argument("--start", help="first calendar day (YYYY-MM-DD); default today")
    ap.add_argument("--days", type=int, help="trading days to scan")
    ap.add_argument("--tickers", help="comma-separated tickers instead of the calendar")
    ap.add_argument("--max", type=int, help="cap on tickers")
    ap.add_argument("--no-log", action="store_true", help="do not touch the scorecard")
    ap.add_argument("--data-dir", help=argparse.SUPPRESS)
    a = ap.parse_args(argv)

    t0 = time.time()
    s = load_settings()
    if a.days:
        s.days_ahead = a.days
    if a.max:
        s.max_tickers = a.max
    data_dir = Path(a.data_dir) if a.data_dir else snapshot.DATA_DIR
    log = lambda m: print(m, flush=True)

    now = pd.Timestamp.now(tz=tc.ET)
    is_open = tc.market_open(now)
    indicative = not is_open
    as_of = tc.today_et()
    provider = get_provider()
    log(f"Earnings Evaluator scan  {now:%Y-%m-%d %H:%M} ET  market {'OPEN' if is_open else 'CLOSED (indicative)'}  "
        f"source {provider.name}")

    problems: list[str] = []
    if a.tickers:
        cal, problems = tickers_calendar([t.strip().upper() for t in a.tickers.split(",") if t.strip()], provider, log)
        sources = {"tickers": "Yahoo (ticker)"}
        days = []
    else:
        start = pd.Timestamp(a.start) if a.start else as_of
        days = tc.trading_days(start, s.days_ahead)
        log(f"Calendar for {len(days)} trading days:")
        cal, sources, problems = build_calendar(days, s, log)
    log(f"{len(cal)} tickers to analyze")

    try:
        spy = provider.history("SPY", as_of - pd.Timedelta(days=60), as_of + pd.Timedelta(days=1))
        spy_run = runup(spy, as_of)
    except DataError as e:
        spy_run = {}
        problems.append(f"SPY run-up unavailable: {e}")

    results = {}
    for i, row in enumerate(cal, 1):
        res = analyze_ticker(row, provider, s, as_of=as_of, now=now)
        if spy_run and res.get("runup"):
            res["runup"].update({f"vs_spy{n}": res["runup"][f"chg{n}"] - spy_run.get(f"chg{n}", float("nan"))
                                 for n in (5, 10, 20)})
        results[row["ticker"]] = res
        tag = res["error"] or (f"{len(res['trades'])} structures, implied {res.get('implied_abs_pct', float('nan')):.1f}% "
                               f"vs model {res.get('expected_abs_pct', float('nan')):.1f}%")
        log(f"  [{i}/{len(cal)}] {row['ticker']:<6} {tag}")

    ranking = rank(list(results.values()), s, now=now)
    meta = {"created": now.isoformat(), "as_of": str(as_of.date()), "market_open": is_open, "indicative": indicative,
            "provider": provider.name, "calendar_sources": sources, "days": [str(d.date()) for d in days],
            "problems": problems + getattr(provider, "problems", []), "n_tickers": len(cal),
            "duration_s": round(time.time() - t0, 1), "settings": s.to_dict(), "spy_runup": spy_run}
    snap = {"meta": meta, "calendar": cal, "tickers": results, "ranking": ranking}
    path = snapshot.write(snap, now, data_dir)
    log(f"\nSnapshot written: {path.relative_to(data_dir.parent)}  ({path.stat().st_size / 1024:,.0f} KB)")

    # ---- scorecard: settle open rows always; log new setups only during market hours
    if not a.no_log:
        sc_path = data_dir / "scorecard.csv"
        sc = scorecard.load(sc_path)
        sc, notes = scorecard.settle(sc, provider, now, s.commission)
        for n in notes:
            log(f"  scorecard: {n}")
        if indicative:
            log("  scorecard: market closed, so this scan is indicative and nothing new was logged")
        else:
            before = len(sc)
            for mode in MODES:
                sc = scorecard.log_cards(sc, ranking["cards"][mode][: s.max_cards], results,
                                         str(path.relative_to(data_dir)), now, s)
            log(f"  scorecard: {len(sc) - before} new setups logged")
        scorecard.save(sc, sc_path)

    # ---- summary
    for mode in MODES:
        log(f"\n{mode}: names left after each gate")
        for name, n in ranking["funnel"][mode]:
            log(f"  {n:>4}  {name}")
        cards = ranking["cards"][mode][: s.max_cards]
        if not cards:
            log("  No setups passed every gate. That is a valid result.")
        for c in cards:
            t = c["trade"]
            log(f"  {c['ticker']:<6} {t['structure']:<20} {t['legs']:<32} EV ${t['ev_fill']:,.0f} / max loss "
                f"${t['max_loss']:,.0f}  P(profit) {t['p_profit']:.0%}  [{c['tier']}]")
    log(f"\nDone in {time.time() - t0:,.0f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Build the historical earnings-reaction dataset, run the walk-forward test, fit and cache the direction model.

    python -m scanner.train_direction                    # full build (first run: 30-60 min of Yahoo requests)
    python -m scanner.train_direction --if-older-than 7  # skip unless the saved model is over 7 days old

Raw per-ticker data is cached in data/cache/ (not committed). The model and its test report go to data/models/.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import pandas as pd

from core import direction
from core import trading_calendar as tc
from core.earnings import build_history
from core.snapshot import DATA_DIR, list_snapshots, read
from providers import DataError
from providers.yahoo import YahooData

CACHE = DATA_DIR / "cache"
UNIVERSE = DATA_DIR / "universe.csv"
SP500_URL = "https://en.wikipedia.org/wiki/List_of_S%26P_500_companies"


def build_universe(log) -> list[str]:
    """S&P 500 constituents (Wikipedia) plus every ticker our snapshots have seen. Saved to data/universe.csv."""
    tickers, source = set(), []
    try:
        import io
        import requests
        html = requests.get(SP500_URL, timeout=20, headers={"User-Agent": "Mozilla/5.0 (research script)"}).text
        t = pd.read_html(io.StringIO(html))[0]
        tickers |= {str(x).replace(".", "-").upper() for x in t["Symbol"]}
        source.append(f"S&P 500 list from Wikipedia ({len(t)})")
    except Exception as e:
        log(f"  S&P 500 list unavailable ({type(e).__name__}); using snapshot tickers only")
    seen = set()
    for p in list_snapshots():
        try:
            seen |= set(read(p).get("tickers", {}).keys())
        except Exception:
            pass
    tickers |= seen
    source.append(f"snapshot tickers ({len(seen)})")
    out = sorted(tickers)
    pd.DataFrame({"ticker": out}).to_csv(UNIVERSE, index=False)
    log(f"  universe: {len(out)} tickers ({'; '.join(source)})")
    return out


def cached(name: str, max_age_days: float, fetch):
    CACHE.mkdir(parents=True, exist_ok=True)
    path = CACHE / f"{name}.pkl"
    if path.exists() and (time.time() - path.stat().st_mtime) < max_age_days * 86400:
        return pd.read_pickle(path)
    val = fetch()
    pd.to_pickle(val, path)
    return val


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--if-older-than", type=float, help="days; skip if the saved model is newer")
    ap.add_argument("--max-tickers", type=int, default=0)
    ap.add_argument("--cache-days", type=float, default=7)
    a = ap.parse_args(argv)
    log = lambda m: print(m, flush=True)
    rep_path = direction.MODEL_DIR / "direction_report.json"
    if a.if_older_than and rep_path.exists() and \
            (time.time() - rep_path.stat().st_mtime) < a.if_older_than * 86400:
        log("Direction model is recent; skipping retrain.")
        return 0

    t0 = time.time()
    y = YahooData()
    as_of = tc.today_et()
    start = as_of - pd.DateOffset(years=11)
    log("Building universe")
    tickers = build_universe(log)
    if a.max_tickers:
        tickers = tickers[: a.max_tickers]
    spy = cached("SPY_px", 1, lambda: y.history("SPY", start, as_of + pd.Timedelta(days=1)))["Close"]
    vix = cached("VIX_px", 1, lambda: y.history("^VIX", start, as_of + pd.Timedelta(days=1)))["Close"]

    rows, failed = [], {}
    for i, t in enumerate(tickers, 1):
        try:
            ed = cached(f"{t}_ed", a.cache_days, lambda: y.earnings_dates(t, limit=48))
            px = cached(f"{t}_px", a.cache_days, lambda: y.history(t, start, as_of + pd.Timedelta(days=1)))
            hist = build_history(list(ed.index), px, as_of + pd.Timedelta(days=1), lookback_years=11, as_of=as_of)
            rows += direction.ticker_events(t, hist, px, ed, spy, vix)
        except DataError as e:
            failed[type(e).__name__] = failed.get(type(e).__name__, 0) + 1
        except Exception as e:
            failed[type(e).__name__] = failed.get(type(e).__name__, 0) + 1
        if i % 25 == 0 or i == len(tickers):
            log(f"  [{i}/{len(tickers)}] {len(rows):,} events so far")

    df = pd.DataFrame(rows)
    if df.empty:
        log("No events built; nothing saved.")
        return 1
    log(f"{len(df):,} events from {df['ticker'].nunique()} tickers, {df['date'].min():%Y} to {df['date'].max():%Y}. "
        f"Failed: {failed or 'none'}")
    log("Walk-forward test (train on earlier years, test on each later year)")
    report = direction.walk_forward(df)
    for f in report.get("folds", []):
        log(f"  {f['year']}: n={f['n_test']:>5}  log loss {f['logloss_model']:.4f} vs baseline "
            f"{f['logloss_baseline']:.4f}  accuracy {f['accuracy']:.1%} vs {f['baseline_accuracy']:.1%}")
    if report["status"] == "ok":
        log(f"Pooled: skill {report['skill_pct']:+.2f}%  (90% CI of log-loss gain {report['improvement_ci90'][0]:+.4f} "
            f"to {report['improvement_ci90'][1]:+.4f}),  folds improved {report['folds_improved']}/{report['n_folds']}")
        log(f"AUC flat-vs-move {report['auc_flat_vs_move']:.3f}   AUC up-vs-down {report['auc_up_vs_down']:.3f}")
        log(f"Beats baseline: {'YES' if report['passes'] else 'NO'}")
    model = direction.make_model().fit(df[direction.FEATURES], df["y"])
    meta = {"trained_at": pd.Timestamp.now(tz=tc.ET).isoformat(), "n_events": len(df),
            "n_tickers": int(df["ticker"].nunique()), "first": str(df["date"].min().date()),
            "last": str(df["date"].max().date()), "band_mult": direction.BAND_MULT,
            "class_share": df["y"].value_counts(normalize=True).round(4).to_dict()}
    direction.save(model, report, meta)
    log(f"Saved data/models/direction.joblib and direction_report.json  ({time.time() - t0:,.0f}s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())

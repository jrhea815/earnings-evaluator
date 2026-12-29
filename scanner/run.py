"""The scan: earnings calendar -> every ticker through both rules -> up to 5 cards -> a snapshot in data/.

    python -m scanner.run                       # reports in the next 5 trading days (config.days_ahead)
    python -m scanner.run --days 10 --max 100
    python -m scanner.run --start 2027-01-12    # a later window (indicative)
    python -m scanner.run --tickers NKE,FDX     # specific names (report date from Yahoo)

The page only reads the snapshot. Outside market hours the scan is labeled "Indicative" and nothing is appended to
data/picks.csv. One bad ticker never stops the scan.
"""
from __future__ import annotations

import argparse
import dataclasses
import sys
import time
from pathlib import Path

import pandas as pd

from config import CONFIG, MAX_DAYS_AHEAD, Config
from core import inplay, picks, snapshot
from core import trading_calendar as tc
from core.pipeline import analyze_ticker
from core.ranking import rank
from providers import DataError, get_provider
from providers.nasdaq import calendar_day

SECRET_KEYS = ("TRADIER_TOKEN", "TRADIER_SANDBOX")


def clamp_days(n) -> int:
    """Trading days of reports to scan: 1 to MAX_DAYS_AHEAD (about 2 months)."""
    return max(1, min(int(n), MAX_DAYS_AHEAD))


def local_secrets() -> dict:
    """Environment variables, overlaid by .streamlit/secrets.toml if present."""
    import os
    import tomllib
    out = {k: os.environ[k] for k in SECRET_KEYS if os.environ.get(k)}
    p = Path(__file__).resolve().parents[1] / ".streamlit" / "secrets.toml"
    try:
        if p.exists():
            out.update(tomllib.loads(p.read_text(encoding="utf-8")))
    except (OSError, tomllib.TOMLDecodeError):
        pass
    return out


def build_calendar(days, cfg: Config, log) -> tuple[list[dict], dict, list[str]]:
    rows, sources, problems = [], {}, []
    for d in days:
        got, src, probs = calendar_day(d.date(), cfg.min_market_cap)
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
    cal = cal[~cal["ticker"].str.fullmatch(r"[A-Z]{4}F")]          # OTC foreign ordinaries
    cal = cal[pd.to_numeric(cal["market_cap"], errors="coerce") >= cfg.min_market_cap]
    cal = cal.sort_values("market_cap", ascending=False).head(cfg.max_tickers)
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
    ap.add_argument("--days", type=int, help=f"trading days of reports (1-{MAX_DAYS_AHEAD})")
    ap.add_argument("--tickers", help="comma-separated tickers instead of the calendar")
    ap.add_argument("--max", type=int, help="cap on tickers")
    ap.add_argument("--no-log", action="store_true", help="never append to data/picks.csv")
    ap.add_argument("--data-dir", help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    data_dir = Path(a.data_dir) if a.data_dir else snapshot.DATA_DIR
    return scan(a, data_dir, get_provider(local_secrets()))


def scan(a, data_dir: Path, provider, cfg: Config = CONFIG, now: pd.Timestamp | None = None, log=None) -> int:
    t0 = time.time()
    log = log or (lambda m: print(m, flush=True))
    cfg = dataclasses.replace(cfg, days_ahead=clamp_days(a.days or cfg.days_ahead),
                              max_tickers=a.max or cfg.max_tickers)
    now = pd.Timestamp(now) if now is not None else pd.Timestamp.now(tz=tc.ET)
    is_open = tc.market_open(now)
    as_of = now.tz_convert(tc.ET).tz_localize(None).normalize()
    log(f"Earnings Evaluator scan  {now:%Y-%m-%d %H:%M} ET  market {'OPEN' if is_open else 'CLOSED (indicative)'}  "
        f"source {provider.name}")

    problems: list[str] = []
    if a.tickers:
        cal, problems = tickers_calendar([t.strip().upper() for t in a.tickers.split(",") if t.strip()], provider, log)
        sources, days = {"tickers": "Yahoo (ticker)"}, []
    else:
        start = pd.Timestamp(a.start) if a.start else as_of
        days = tc.trading_days(start, cfg.days_ahead)
        log(f"Calendar for {len(days)} trading days:")
        cal, sources, problems = build_calendar(days, cfg, log)
    log(f"{len(cal)} reports to check")

    results = []
    for i, row in enumerate(cal, 1):
        res = analyze_ticker(row, provider, cfg, as_of=as_of, now=now)
        results.append(res)
        c, sk = res["card"], res["skip"]
        tag = (f"TRADE {c['structure']}  EV {c['ev']:+.0f}  ({c['ev_per_risk']:.0%} of risk)" if c
               else f"skip: {sk['rule']} ({sk['why'][:90]})")
        log(f"  [{i}/{len(cal)}] {row['ticker']:<6} {tag}")

    ranked = rank(results, cfg)
    prev, _ = snapshot.latest(data_dir)
    in_play = inplay.carry(prev, now)
    held = {inplay.key(c) for c in in_play}
    cards = [c for c in ranked["cards"] if inplay.key(c) not in held]
    by_size = {k: [c for c in v if inplay.key(c) not in held] for k, v in ranked["by_size"].items()}
    pool = [c for c in ranked["pool"] if inplay.key(c) not in held]
    meta = {"created": now.isoformat(), "as_of": str(as_of.date()), "market_open": is_open, "indicative": not is_open,
            "provider": provider.name, "calendar_sources": sources, "days": [str(d.date()) for d in days],
            "n_scanned": ranked["n_scanned"], "n_trades": len(cards), "n_passed": ranked["n_passed"],
            "problems": problems + list(getattr(provider, "problems", []))[:50],
            "duration_s": round(time.time() - t0, 1), "config": cfg.to_dict()}
    snap = {"meta": meta, "cards": cards, "by_size": by_size, "pool": pool, "in_play": in_play, "skipped": ranked["skipped"],
            "funnel": ranked["funnel"]}
    path = snapshot.write(snap, now, data_dir)
    log(f"\nSnapshot written: {path.name}  ({path.stat().st_size / 1024:,.0f} KB)")

    pk = data_dir / "picks.csv"
    try:
        n = picks.fill_outcomes(pk, provider, now, log)
        if n:
            log(f"picks.csv: filled {n} reaction closes")
    except Exception as e:                       # never lose a scan over the log
        log(f"picks.csv: could not fill outcomes ({type(e).__name__}: {e})")
    if is_open and not a.no_log:
        log(f"picks.csv: appended {picks.append(pk, inplay.all_cards(snap), now.isoformat())} trades")
    else:
        log("picks.csv: market closed, so this scan is indicative and nothing was appended")

    print_summary(snap, log)
    log(f"\nDone in {time.time() - t0:.0f}s")
    return 0


def print_summary(snap: dict, log) -> None:
    m = snap["meta"]
    log(f"\n{m['n_scanned']} reports scanned, {m['n_trades']} trades" + ("  (INDICATIVE)" if m["indicative"] else ""))
    log("\nNames removed by each rule:")
    for f in snap["funnel"]:
        log(f"  {f['removed']:>4}  {f['rule']:<34} {f['left']:>4} left")
    for i, c in enumerate(snap["cards"], 1):
        log("\n" + card_text(c, i))
    from config import SIZE_BUCKETS, size_label
    for k, *_ in SIZE_BUCKETS:
        cs = (snap.get("by_size") or {}).get(k) or []
        log(f"\n{size_label(k)}: " + (", ".join(f"{c['ticker']} {c['structure']} max loss ${c['max_loss']:,.0f}"
                                               for c in cs) or "none"))
    if snap["in_play"]:
        log("\nIn play: " + ", ".join(f"{c['ticker']} {c['structure']}" for c in snap["in_play"]))


def card_text(c: dict, i: int) -> str:
    from core.exitplan import fmt_time, money, usd0
    rep, p = c["report"], c["plan"]
    legs = " / ".join(f"{'BUY' if l['qty'] > 0 else 'SELL'} {l['strike']:g} {'call' if l['kind'] == 'C' else 'put'}"
                      for l in c["legs"])
    exp = pd.Timestamp(c["expiry"])
    rd = pd.Timestamp(rep["date"])
    pay = (f"Pay {money(c['net_fill'] / 100)} or less" if c["net_fill"] > 0
           else f"Collect {money(-c['net_fill'] / 100)} or more")
    out = [f"{i}  {c['ticker']:<5} {c['structure']}{' (' + c['note'] + ')' if c['note'] else ''}   Reports "
           f"{rd:%a %b} {rd.day} {rep['session']}" + ("   THIN EDGE" if c["thin_edge"] else ""),
           f"   {legs}, exp {exp:%b} {exp.day}     Enter by {fmt_time(c['enter_by'])} ET",
           f"   {pay}   Max loss {usd0(c['max_loss'])}   EV {usd0(c['ev'], True)} ({c['ev_per_risk']:.0%} of risk)   "
           f"Chance of profit {c['p_profit']:.0%}   EV range {usd0(c['ev_lo'], True)} to {usd0(c['ev_hi'], True)}",
           f"   WHY    {c['why']} ({c['implied_method']})",
           f"   CHART  {c['chart_text']}"]
    if c.get("wide_spreads"):
        out.append("   Wide spreads: use a limit order.")
    rx = pd.Timestamp(p["reaction_day"])
    out.append(f"   EXIT PLAN ({rx:%a %b} {rx.day})")
    out += [f"     {k:<13} {v}" for k, v in p["lines"]]
    out += [f"   {n}" for n in p["notes"]]
    return "\n".join(out)


if __name__ == "__main__":
    sys.exit(main())

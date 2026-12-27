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

from core import direction, logs, paper, scorecard, snapshot
from scanner import publish
from core import trading_calendar as tc
from core.analyze import analyze_ticker, runup
from core.event_vol import atm_snapshot
from core.ranking import MODES, rank
from core.settings import MAX_DAYS_AHEAD, Settings
from providers import DataError, get_provider
from providers.nasdaq import calendar_day

SETTINGS_FILE = snapshot.DATA_DIR / "settings.json"


def clamp_days(n) -> int:
    """Trading days of reports to scan: 1 to MAX_DAYS_AHEAD (about 2 months)."""
    return max(1, min(int(n), MAX_DAYS_AHEAD))


def load_settings(path: str | None = None) -> Settings:
    """Scanner settings: defaults, overridden by data/settings.json (or `path`) when present."""
    try:
        return Settings.from_dict(json.loads(Path(path or SETTINGS_FILE).read_text(encoding="utf-8")))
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


SECRET_KEYS = ("TRADIER_TOKEN", "TRADIER_SANDBOX", "GITHUB_TOKEN", "GITHUB_REPO", "GITHUB_BRANCH")


def local_secrets() -> dict:
    """Environment variables (the app passes its secrets this way), overlaid by .streamlit/secrets.toml if present."""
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


def ticker_fundamentals(provider, ticker: str, res: dict) -> dict:
    """Estimates, earnings history and P/E vs sector peers (data/peers.csv). Failures are recorded, not raised."""
    from core import fundamentals as fu
    try:
        f = fu.summarize(provider.fundamentals(ticker))
    except Exception as e:
        return {"errors": [f"fundamentals: {type(e).__name__}: {str(e)[:120]}"]}
    f["peers"] = fu.peer_compare(ticker, f.get("sector"), f.get("trailing_pe"), f.get("forward_pe"),
                                 f.get("market_cap"), fu.load_peers())
    return f


def scan_context(provider, as_of, data_dir: Path, problems: list, log) -> dict:
    """Scan-wide inputs: VIX, SPY and VIX closes, the cached direction model and the paper logs."""
    ctx = {"vix": float("nan"), "spy_close": None, "vix_close": None}
    try:
        vh = provider.history("^VIX", as_of - pd.Timedelta(days=400), as_of + pd.Timedelta(days=1))
        ctx["vix_close"] = vh["Close"]
        ctx["vix"] = float(vh["Close"].iloc[-1])
    except DataError as e:
        problems.append(f"VIX unavailable: {e}")
    try:
        ctx["spy_close"] = provider.history("SPY", as_of - pd.Timedelta(days=400), as_of + pd.Timedelta(days=1))["Close"]
    except DataError as e:
        problems.append(f"SPY history unavailable: {e}")
    ctx["direction_model"] = direction.load(data_dir / "models")
    if ctx["direction_model"] is None:
        log("  direction model: none saved yet (run python -m scanner.train_direction)")
    ctx["iv_history"] = logs.load_iv(data_dir / "iv_history.csv")
    ctx["straddle_log"] = logs.load_straddles(data_dir / "straddle_log.csv")
    return ctx


def score_paper(results: dict, straddle_log: pd.DataFrame, s: Settings) -> dict:
    """Heuristic score and quintile for every paper-eligible name, against current names plus logged history."""
    rows = [{"ticker": t, **r["paper"]["features"]} for t, r in results.items()
            if (r.get("paper") or {}).get("eligible")]
    if not rows:
        return {"n_eligible": 0, "pool": 0, "reliable": False}
    cur = pd.DataFrame(rows)
    hist = straddle_log.rename(columns={f"f_{k}": k for k in paper.FEATURES})
    hist = hist[list(paper.FEATURES)] if len(hist) else None
    scored = paper.heuristic_scores(cur, s.paper_weights, s.paper_signs, pool=hist)
    pool_scores = (paper.heuristic_scores(hist, s.paper_weights, s.paper_signs, pool=cur)["score"]
                   if hist is not None and len(hist) else None)
    q, n, reliable = paper.quintiles(scored["score"], pool_scores)
    for (_, r), quint in zip(scored.iterrows(), q):
        p = results[r["ticker"]]["paper"]
        p.update(score=float(r["score"]), n_features=int(r["n_features"]), quintile=quint)
    return {"n_eligible": len(rows), "pool": n, "reliable": reliable}


def iv30_for(provider, ticker: str, as_of, r: float) -> dict | None:
    """30-day ATM IV for an IV-watch name (two expiries around 30 days)."""
    exps = provider.expirations(ticker)
    spot = float(provider.spot(ticker))
    dated = [(e, tc.year_fraction(as_of, e)) for e in exps if tc.year_fraction(as_of, e) > 0]
    below = [x for x in dated if x[1] <= 30 / 365][-1:]
    above = [x for x in dated if x[1] > 30 / 365][:1]
    pts = []
    for e, T in below + above:
        c, p = provider.chain(ticker, e)
        snap = atm_snapshot(c, p, spot, T, r)
        if snap and snap["iv_source"] == "two-sided quotes":
            pts.append((T, snap["iv"]))
    iv = paper.iv30(pts)
    return {"ticker": ticker, "iv30": iv, "spot": spot} if iv == iv else None


def log_paper(results, watch, provider, context, now, data_dir: Path, as_of, s, log) -> None:
    """Live, late-session scans only: IV history, straddle entries (t-1) and exits (t+1)."""
    if not logs.late_session(now):
        log("  paper logs: only live scans at or after 2:30 PM ET record IV and straddle quotes")
        return
    iv_rows = [{"ticker": t, "iv30": r["paper"]["iv30"], "spot": r["spot"]} for t, r in results.items()
               if (r.get("paper") or {}).get("iv30") == (r.get("paper") or {}).get("iv30")
               and (r.get("paper") or {}).get("iv30") is not None]
    for w in watch:
        try:
            got = iv30_for(provider, w["ticker"], as_of, s.risk_free)
            if got:
                iv_rows.append(got)
        except DataError:
            continue
    ivh = logs.upsert_iv(context["iv_history"], iv_rows, now)
    logs.save(ivh, data_dir / "iv_history.csv")
    sl, n_in = logs.log_entries(context["straddle_log"], results, now)
    sl, notes = logs.log_exits(sl, provider, now)
    logs.save(sl, data_dir / "straddle_log.csv")
    log(f"  paper logs: {len(iv_rows)} IV readings, {n_in} straddle entries, {len(notes)} exit notes")
    for n in notes:
        log(f"    {n}")


def timing_pass(provider, s, as_of, start, log) -> dict:
    """Light pre/post-earnings pass for the Before & After Earnings screens (no model fits, no structures)."""
    import dataclasses
    from core import timing
    out = {"pre": [], "post": [], "problems": []}
    w = s.timing_window_days
    pre_days = tc.trading_days(start, s.pre_entry_days + w + 1)[s.pre_entry_days:]
    post_days, d = [], as_of
    for _ in range(w):
        d = tc.previous_session(d)
        post_days.append(d)
    for mode, days, cap in (("pre", pre_days, s.timing_max_pre), ("post", post_days[::-1], s.timing_max_post)):
        log(f"Before/after earnings, {mode}: calendar for {len(days)} sessions")
        cal, _, probs = build_calendar(days, dataclasses.replace(s, max_tickers=cap), lambda m: None)
        out["problems"] += probs
        for i, row in enumerate(cal, 1):
            try:
                x = timing.light_inputs(row, provider, s, as_of, mode)
            except Exception as e:          # one bad name never stops the scan; it is recorded
                x = {"ticker": row["ticker"], "report_date": str(row["report_date"]), "mode": mode,
                     "error": f"{type(e).__name__}: {str(e)[:120]}"}
            out[mode].append(x)
        log(f"  {mode}: {len(cal)} names, {sum(1 for x in out[mode] if not x.get('error'))} fetched")
    eligible, funnel = timing.pre_gates(out["pre"], s)
    out["pre_meta"] = {"funnel": funnel, **timing.score_pre(eligible)}
    for x in out["pre"]:
        x["eligible"] = x in eligible
    out["hv_iv_meta"] = timing.tag_hv_iv([x for x in out["pre"] if not x.get("error")],
                                         [x for x in out["post"] if not x.get("error")], as_of)
    return out


def log_timing(timing_out: dict, provider, now, data_dir: Path, s, log) -> None:
    """Forward test with real quotes: pre-earnings straddle at the entry close and at the exit close."""
    from core import timing
    if not logs.late_session(now):
        return
    path = data_dir / "pre_straddle_log.csv"
    lg = timing.load_log(path)
    lg, n_in = timing.log_pre_entries(lg, [x for x in timing_out.get("pre", []) if x.get("eligible")], now, s.fill_share)
    lg, notes = timing.log_pre_exits(lg, provider, now, s.fill_share)
    if n_in or notes:
        lg.to_csv(path, index=False)
    log(f"  pre-earnings log: {n_in} entries, {len(notes)} exit notes")
    for n in notes:
        log(f"    {n}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Earnings Evaluator scan")
    ap.add_argument("--start", help="first calendar day (YYYY-MM-DD); default today")
    ap.add_argument("--days", type=int, help="trading days to scan")
    ap.add_argument("--tickers", help="comma-separated tickers instead of the calendar")
    ap.add_argument("--max", type=int, help="cap on tickers")
    ap.add_argument("--no-log", action="store_true", help="do not touch the scorecard")
    ap.add_argument("--no-timing", action="store_true", help="skip the before/after-earnings pass")
    ap.add_argument("--data-dir", help=argparse.SUPPRESS)
    ap.add_argument("--settings", help="settings JSON to use instead of data/settings.json")
    ap.add_argument("--lock-file", help=argparse.SUPPRESS)
    ap.add_argument("--publish", action="store_true",
                    help="commit the new data/ files to GitHub (needs GITHUB_TOKEN and GITHUB_REPO)")
    a = ap.parse_args(argv)
    data_dir = Path(a.data_dir) if a.data_dir else snapshot.DATA_DIR
    before = publish.listing(data_dir) if a.publish else {}
    try:
        code = _scan(a, data_dir)
        if a.publish and code == 0:
            _publish(data_dir, before)
        return code
    finally:
        if a.lock_file:
            Path(a.lock_file).unlink(missing_ok=True)


def _publish(data_dir: Path, before: dict) -> None:
    cfg = publish.settings_from(local_secrets())
    if cfg is None:
        print("Not saved to GitHub: set GITHUB_TOKEN and GITHUB_REPO secrets to keep scans after the app restarts.",
              flush=True)
        return
    up, gone = publish.changes(before, publish.listing(data_dir))
    try:
        sha = publish.commit_files(cfg, data_dir, up, gone,
                                   f"Scan from the app {pd.Timestamp.now(tz=tc.ET):%Y-%m-%d %H:%M} ET")
        print(f"Saved to GitHub: {len(up)} files updated, {len(gone)} removed ({sha[:7]})." if sha
              else "Nothing new to save to GitHub.", flush=True)
    except (publish.PublishError, OSError) as e:
        print(f"Saving to GitHub failed: {e}", flush=True)


def _scan(a, data_dir: Path) -> int:
    t0 = time.time()
    s = load_settings(a.settings)
    if a.days:
        s.days_ahead = a.days
    s.days_ahead = clamp_days(s.days_ahead)
    if a.max:
        s.max_tickers = a.max
    if a.no_timing:
        s.timing_on = False
    log = lambda m: print(m, flush=True)

    now = pd.Timestamp.now(tz=tc.ET)
    is_open = tc.market_open(now)
    indicative = not is_open
    as_of = tc.today_et()
    provider = get_provider(local_secrets())
    log(f"Earnings Evaluator scan  {now:%Y-%m-%d %H:%M} ET  market {'OPEN' if is_open else 'CLOSED (indicative)'}  "
        f"source {provider.name}")

    problems: list[str] = []
    if a.tickers:
        cal, problems = tickers_calendar([t.strip().upper() for t in a.tickers.split(",") if t.strip()], provider, log)
        sources = {"tickers": "Yahoo (ticker)"}
        days = []
        watch = []
    else:
        start = pd.Timestamp(a.start) if a.start else as_of
        days = tc.trading_days(start, s.days_ahead)
        log(f"Calendar for {len(days)} trading days:")
        cal, sources, problems = build_calendar(days, s, log)
        watch = []
        if is_open and not a.start and s.iv_watch_days > s.days_ahead:
            extra = tc.trading_days(start, s.iv_watch_days)[s.days_ahead:]
            log(f"IV watch list for {len(extra)} more trading days:")
            watch, _, wprobs = build_calendar(extra, s, log)
            problems += wprobs
    log(f"{len(cal)} tickers to analyze")

    try:
        spy = provider.history("SPY", as_of - pd.Timedelta(days=60), as_of + pd.Timedelta(days=1))
        spy_run = runup(spy, as_of)
    except DataError as e:
        spy_run = {}
        problems.append(f"SPY run-up unavailable: {e}")

    context = scan_context(provider, as_of, data_dir, problems, log)
    results = {}
    for i, row in enumerate(cal, 1):
        res = analyze_ticker(row, provider, s, as_of=as_of, now=now, context=context)
        if not res.get("error"):
            res["fundamentals"] = ticker_fundamentals(provider, row["ticker"], res)
        if spy_run and res.get("runup"):
            res["runup"].update({f"vs_spy{n}": res["runup"][f"chg{n}"] - spy_run.get(f"chg{n}", float("nan"))
                                 for n in (5, 10, 20)})
        results[row["ticker"]] = res
        tag = res["error"] or (f"{len(res['trades'])} structures, implied {res.get('implied_abs_pct', float('nan')):.1f}% "
                               f"vs model {res.get('expected_abs_pct', float('nan')):.1f}%")
        log(f"  [{i}/{len(cal)}] {row['ticker']:<6} {tag}")

    timing_out = None
    if s.timing_on and not a.tickers:
        timing_out = timing_pass(provider, s, as_of, start, log)

    ranking = rank(list(results.values()), s, now=now)
    paper_meta = score_paper(results, context["straddle_log"], s)
    meta = {"created": now.isoformat(), "as_of": str(as_of.date()), "market_open": is_open, "indicative": indicative,
            "provider": provider.name, "calendar_sources": sources, "days": [str(d.date()) for d in days],
            "problems": problems + getattr(provider, "problems", []), "n_tickers": len(cal),
            "duration_s": round(time.time() - t0, 1), "settings": s.to_dict(), "spy_runup": spy_run,
            "vix": context.get("vix"), "paper": paper_meta,
            "direction_model": (context["direction_model"] or {}).get("meta") if context.get("direction_model") else None,
            "direction_report": (context["direction_model"] or {}).get("report") if context.get("direction_model") else None}
    snap = {"meta": meta, "calendar": cal, "tickers": results, "ranking": ranking, "timing": timing_out}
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
        log_paper(results, watch, provider, context, now, data_dir, as_of, s, log)
        if timing_out and not indicative:
            log_timing(timing_out, provider, now, data_dir, s, log)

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

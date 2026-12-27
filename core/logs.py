"""Logs the scanner keeps in data/ for the paper screener's future model:

  iv_history.csv   one 30-day ATM IV per ticker per day (live scans only)  -> the 5-session IV change feature
  straddle_log.csv real ATM straddle quotes at t-1 (entry) and t+1 (exit) for every name in the paper's universe,
                   with the eight features at entry -> Y_mid = (entry mid - exit mid) / entry mid, the training target

Only live, market-hours scans at or after 14:30 ET write quotes (the same-day last scan overwrites an earlier one),
so entries and exits are near-close prices. Every eligible name is logged, not just top-ranked ones, to avoid
selection bias in the training set.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from core import trading_calendar as tc
from core.paper import FEATURES, straddle_quote

IV_COLS = ["date", "ticker", "iv30", "spot", "logged_at"]
LOG_COLS = (["ticker", "report_date", "session", "expiry", "strike", "entry_date", "entry_logged_at", "entry_bid",
             "entry_ask", "entry_mid", "entry_spot", "entry_spread_pct"] + [f"f_{k}" for k in FEATURES]
            + ["score", "exit_date", "exit_logged_at", "exit_bid", "exit_ask", "exit_mid", "exit_spot", "y_mid"])
TEXT = {"ticker", "report_date", "session", "expiry", "entry_date", "entry_logged_at", "exit_date", "exit_logged_at",
        "date", "logged_at"}
LATE_MINUTES = 14 * 60 + 30


def _load(path: Path, cols: list[str]) -> pd.DataFrame:
    df = pd.read_csv(path, dtype=str) if Path(path).exists() else pd.DataFrame(columns=cols)
    for c in cols:
        if c not in df:
            df[c] = np.nan
        df[c] = df[c].astype(object) if c in TEXT else pd.to_numeric(df[c], errors="coerce")
    return df[cols]


def load_iv(path: Path) -> pd.DataFrame:
    return _load(path, IV_COLS)


def load_straddles(path: Path) -> pd.DataFrame:
    return _load(path, LOG_COLS)


def late_session(now: pd.Timestamp) -> bool:
    """Live market and at/after 14:30 ET: quotes are close enough to the close to log."""
    now = pd.Timestamp(now).tz_convert(tc.ET)
    return tc.market_open(now) and now.hour * 60 + now.minute >= LATE_MINUTES


def upsert_iv(df: pd.DataFrame, rows: list[dict], now) -> pd.DataFrame:
    """One row per (date, ticker); a later scan the same day replaces the earlier value."""
    if not rows:
        return df
    new = pd.DataFrame([{**r, "date": str(pd.Timestamp(now).tz_convert(tc.ET).date()),
                         "logged_at": pd.Timestamp(now).isoformat()} for r in rows], columns=IV_COLS)
    out = pd.concat([df, new], ignore_index=True)
    return out.drop_duplicates(["date", "ticker"], keep="last").reset_index(drop=True)


def log_entries(df: pd.DataFrame, results: dict, now) -> tuple[pd.DataFrame, int]:
    """Entries for names whose paper t-1 is today (the session before the announcement date)."""
    now = pd.Timestamp(now).tz_convert(tc.ET)
    today = now.tz_localize(None).normalize()
    new = []
    for t, r in results.items():
        p = r.get("paper") or {}
        rep = r.get("report") or {}
        if not p.get("eligible") or not rep:
            continue
        if tc.previous_session(rep["report_date"]) != today:
            continue
        st = p["straddle"]
        row = {"ticker": t, "report_date": rep["report_date"], "session": rep.get("assumed_session"),
               "expiry": p["front"], "strike": p["strike"], "entry_date": str(today.date()),
               "entry_logged_at": now.isoformat(), "entry_bid": st["bid"], "entry_ask": st["ask"],
               "entry_mid": st["mid"], "entry_spot": r["spot"], "entry_spread_pct": st["spread_pct"],
               "score": p.get("score")}
        row.update({f"f_{k}": (p.get("features") or {}).get(k) for k in FEATURES})
        new.append(row)
    if not new:
        return df, 0
    out = pd.concat([df, pd.DataFrame(new, columns=LOG_COLS)], ignore_index=True)
    out = out.drop_duplicates(["ticker", "report_date"], keep="last").reset_index(drop=True)
    return _load_types(out), len(new)


def _load_types(df):
    for c in LOG_COLS:
        df[c] = df[c].astype(object) if c in TEXT else pd.to_numeric(df[c], errors="coerce")
    return df


def log_exits(df: pd.DataFrame, provider, now) -> tuple[pd.DataFrame, list[str]]:
    """Exits for logged entries whose t+1 (the session after the announcement date) is today."""
    from providers.base import DataError
    now = pd.Timestamp(now).tz_convert(tc.ET)
    today = now.tz_localize(None).normalize()
    notes = []
    df = df.copy()
    for i, r in df.iterrows():
        if pd.isna(r["entry_mid"]):
            continue
        if not pd.isna(r["exit_mid"]) and r["exit_date"] != str(today.date()):   # already exited on an earlier day
            continue
        if tc.next_session(r["report_date"]) != today:
            continue
        try:
            calls, puts = provider.chain(r["ticker"], str(r["expiry"]))
            q = straddle_quote(calls, puts, float(r["strike"]))
            spot = float(provider.spot(r["ticker"]))
        except DataError as e:
            notes.append(f"{r['ticker']}: exit quotes unavailable ({e})")
            continue
        if q["stale"]:
            notes.append(f"{r['ticker']}: exit straddle has no two-sided quote")
            continue
        df.at[i, "exit_date"] = str(today.date())
        df.at[i, "exit_logged_at"] = now.isoformat()
        df.at[i, "exit_bid"], df.at[i, "exit_ask"], df.at[i, "exit_mid"] = q["bid"], q["ask"], q["mid"]
        df.at[i, "exit_spot"] = spot
        df.at[i, "y_mid"] = (float(r["entry_mid"]) - q["mid"]) / float(r["entry_mid"])
        notes.append(f"{r['ticker']}: exit logged, short-straddle return at mid {df.at[i, 'y_mid']:+.1%}")
    return df, notes


def save(df: pd.DataFrame, path: Path) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(path, index=False)

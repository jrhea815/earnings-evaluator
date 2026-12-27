"""Scorecard: every live (market-hours) scan logs its ranked setups with the entry prices used; later scans
settle them. Written only by the scanner, into data/scorecard.csv, because the web app's files don't persist.

Settling:
  1. On the reaction day, a scan at or after 14:30 ET with live two-sided quotes records the legs' mids
     ("post-earnings quotes").
  2. Once the reaction session has closed, the actual move comes from the daily closes.
  The result uses the quotes when step 1 happened, otherwise the model estimate (value after the IV crush at
  the actual move), labeled as such.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from core import trading_calendar as tc
from core.evaluate import commissions, value_after_crush
from core.pricing import quote
from core.ranking import price_label
from core.structures import Leg, Structure

COLS = ["logged_at", "scan_file", "mode", "ticker", "report_date", "session", "reaction_date", "expiry", "structure",
        "legs", "spot_entry", "net_entry", "max_loss", "ev_fill", "ev_lo", "ev_hi", "p_profit", "ratio",
        "price_bucket", "tier", "implied_abs_pct", "expected_abs_pct", "T1", "time_left", "event_var", "risk_free",
        "dividend_yield", "status", "exit_quotes_at", "exit_value_quotes", "spot_exit_quotes", "actual_move_pct",
        "result", "result_method", "settled_at"]
COMMISSION_DEFAULT = 0.65
TEXT_COLS = ["logged_at", "scan_file", "mode", "ticker", "report_date", "session", "reaction_date", "expiry",
             "structure", "legs", "price_bucket", "tier", "status", "exit_quotes_at", "result_method", "settled_at"]


def _types(df: pd.DataFrame) -> pd.DataFrame:
    """Text columns as object, the rest numeric (pandas 3 won't put a string in an all-NaN float column)."""
    df = df.copy()
    for c in COLS:
        if c not in df:
            df[c] = np.nan
        df[c] = df[c].astype(object) if c in TEXT_COLS else pd.to_numeric(df[c], errors="coerce")
    return df[COLS]


def load(path: Path) -> pd.DataFrame:
    if not Path(path).exists():
        return _types(pd.DataFrame(columns=COLS))
    return _types(pd.read_csv(path, dtype={"ticker": str}))


def save(df: pd.DataFrame, path: Path) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    df[COLS].to_csv(path, index=False)


def log_cards(df: pd.DataFrame, cards: list[dict], tickers: dict, scan_file: str, logged_at, s) -> pd.DataFrame:
    """Append ranked setups. One row per (ticker, report date, mode): a later scan never double-logs it."""
    have = set(zip(df["ticker"].astype(str), df["report_date"].astype(str), df["mode"].astype(str)))
    new = []
    for c in cards:
        t, info = c["trade"], tickers[c["ticker"]]
        key = (c["ticker"], info["report"]["report_date"], c["mode"])
        if key in have:
            continue
        have.add(key)
        legs = [{"qty": l["qty"], "kind": l["kind"], "strike": l["strike"], "iv": l["iv"],
                 "entry": _fill_price(l, s.fill_share)} for l in t["legs_detail"]]
        new.append({
            "logged_at": pd.Timestamp(logged_at).isoformat(), "scan_file": scan_file, "mode": c["mode"],
            "ticker": c["ticker"], "report_date": info["report"]["report_date"],
            "session": info["report"]["assumed_session"], "reaction_date": info["report"]["reaction_date"],
            "expiry": info["expiry1"], "structure": t["structure"], "legs": json.dumps(legs),
            "spot_entry": info["spot"], "net_entry": t["net_fill"], "max_loss": t["max_loss"], "ev_fill": t["ev_fill"],
            "ev_lo": t.get("ev_lo"), "ev_hi": t.get("ev_hi"), "p_profit": t["p_profit"], "ratio": info["ratio"],
            "price_bucket": price_label(info["ratio"], s), "tier": info["tier"],
            "implied_abs_pct": info["implied_abs_pct"], "expected_abs_pct": info["expected_abs_pct"],
            "T1": info["T1"], "time_left": info["time_left"], "event_var": info["event"]["event_var"],
            "risk_free": info["risk_free"], "dividend_yield": info.get("dividend_yield", 0.0), "status": "open"})
    if not new:
        return df
    new_df = _types(pd.DataFrame(new, columns=COLS))
    return _types(pd.concat([df, new_df], ignore_index=True)) if len(df) else new_df


def _fill_price(l: dict, fill_share: float) -> float:
    half = (l["ask"] - l["bid"]) / 2
    return l["mid"] + fill_share * half if l["qty"] > 0 else l["mid"] - fill_share * half


def _structure(row) -> Structure:
    legs = [Leg(int(l["qty"]), l["kind"], float(l["strike"]), 0.0, 0.0, float(l["entry"]), False, float(l["iv"]))
            for l in json.loads(row["legs"])]
    return Structure(row["structure"], row["mode"], "", legs)


def settle(df: pd.DataFrame, provider, now, commission: float = COMMISSION_DEFAULT) -> tuple[pd.DataFrame, list[str]]:
    """Record post-earnings quotes and actual moves for open rows. Returns (df, notes)."""
    from providers.base import DataError
    now = pd.Timestamp(now)
    now = now.tz_localize(tc.ET) if now.tzinfo is None else now.tz_convert(tc.ET)
    today = now.tz_localize(None).normalize()
    minutes = now.hour * 60 + now.minute
    notes = []
    df = _types(df)
    for i, row in df.iterrows():
        if row["status"] != "open":
            continue
        react = pd.Timestamp(row["reaction_date"])
        st = _structure(row)
        comm = commissions(st, commission)
        # step 1: quotes near the reaction close
        if today == react and minutes >= 14 * 60 + 30 and pd.isna(row["exit_quotes_at"]) and tc.market_open(now):
            try:
                calls, puts = provider.chain(row["ticker"], str(row["expiry"]))
                value, ok = 0.0, True
                for l in st.legs:
                    ch = calls if l.kind == "C" else puts
                    r = ch.loc[ch["strike"] == l.strike]
                    q = quote(r["bid"].iloc[0], r["ask"].iloc[0]) if len(r) else {"stale": True}
                    if q["stale"]:
                        ok = False
                        break
                    value += l.qty * q["mid"]
                if ok:
                    df.at[i, "exit_quotes_at"] = now.isoformat()
                    df.at[i, "exit_value_quotes"] = value * 100
                    df.at[i, "spot_exit_quotes"] = provider.spot(row["ticker"])
                    notes.append(f"{row['ticker']}: post-earnings quotes recorded")
            except (DataError, KeyError, IndexError) as e:
                notes.append(f"{row['ticker']}: could not record post-earnings quotes ({e})")
        # step 2: after the reaction close, the actual move and the result
        if now <= tc.session_close(react):
            continue
        try:
            px = provider.history(row["ticker"], react - pd.Timedelta(days=10), react + pd.Timedelta(days=1))
            base = px["Close"][px.index < react].iloc[-1]
            close = px["Close"].loc[react]
        except (DataError, KeyError, IndexError) as e:
            notes.append(f"{row['ticker']}: actual move not available yet ({e})")
            continue
        move = (close / base - 1) * 100
        df.at[i, "actual_move_pct"] = move
        if not pd.isna(df.at[i, "exit_value_quotes"]):
            result = float(df.at[i, "exit_value_quotes"]) - float(row["net_entry"]) - comm
            method = "post-earnings quotes"
        else:
            v = value_after_crush(st, np.array([float(row["spot_entry"]) * (1 + move / 100)]), float(row["T1"]),
                                  float(row["time_left"]), float(row["event_var"]), float(row["risk_free"]),
                                  float(row["dividend_yield"] or 0))
            result = float(v[0]) - float(row["net_entry"]) - comm
            method = "model estimate"
        df.at[i, "result"] = result
        df.at[i, "result_method"] = method
        df.at[i, "status"] = "settled"
        df.at[i, "settled_at"] = now.isoformat()
        notes.append(f"{row['ticker']} {row['structure']}: {move:+.1f}% move, result ${result:,.0f} ({method})")
    return df, notes


def wilson(k: int, n: int, z: float = 1.645) -> tuple[float, float]:
    """90% Wilson interval for a hit rate of k out of n."""
    if n == 0:
        return float("nan"), float("nan")
    p = k / n
    den = 1 + z * z / n
    mid = (p + z * z / (2 * n)) / den
    half = z * ((p * (1 - p) / n + z * z / (4 * n * n)) ** 0.5) / den
    return max(0.0, mid - half), min(1.0, mid + half)


def summary(df: pd.DataFrame, by: str) -> pd.DataFrame:
    """Hit rate (with a 90% interval), average result and average predicted EV by a column, for settled rows."""
    done = df[df["status"] == "settled"].copy()
    if done.empty:
        return pd.DataFrame(columns=[by, "n", "hit_rate", "hit_lo", "hit_hi", "avg_result", "avg_ev"])
    done["win"] = done["result"].astype(float) > 0
    g = done.groupby(by).agg(n=("result", "size"), wins=("win", "sum"), avg_result=("result", "mean"),
                             avg_ev=("ev_fill", "mean")).reset_index()
    g["hit_rate"] = g["wins"] / g["n"]
    ci = [wilson(int(w), int(n)) for w, n in zip(g["wins"], g["n"])]
    g["hit_lo"], g["hit_hi"] = [c[0] for c in ci], [c[1] for c in ci]
    return g[[by, "n", "hit_rate", "hit_lo", "hit_hi", "avg_result", "avg_ev"]].sort_values("n", ascending=False)

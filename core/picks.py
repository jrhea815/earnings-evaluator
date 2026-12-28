"""data/picks.csv: every trade shown during market hours, with its quotes and exit plan, so results can be checked
later. Later scans fill in the actual reaction-close stock price (no option prices are kept, so no P&L is claimed)."""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

COLS = ["scan_time", "ticker", "structure", "legs", "expiry", "report_date", "session", "reaction_date", "enter_by",
        "spot", "net_fill", "net_mid", "max_loss", "ev", "ev_per_risk", "p_profit", "thin_edge", "implied_pct",
        "expected_pct", "take_profit_limit", "take_profit_pnl", "take_profit_text", "flat_band", "check_time",
        "final_exit", "hold_allowed", "hold_reason", "plan_lines", "leg_quotes", "reaction_close", "reaction_move_pct"]


def load(path: Path) -> pd.DataFrame:
    try:
        df = pd.read_csv(path, dtype=str)
    except (FileNotFoundError, pd.errors.EmptyDataError):
        return pd.DataFrame(columns=COLS)
    for c in COLS:
        if c not in df:
            df[c] = None
    return df[COLS]


def row(card: dict, scan_time: str) -> dict:
    p, rep = card["plan"], card["report"]
    return {
        "scan_time": scan_time, "ticker": card["ticker"], "structure": card["structure"],
        "legs": " ".join(f"{'BUY' if l['qty'] > 0 else 'SELL'} {l['strike']:g}{l['kind']}" for l in card["legs"]),
        "expiry": card["expiry"], "report_date": rep["date"], "session": rep["session"],
        "reaction_date": rep["reaction_date"], "enter_by": card["enter_by"], "spot": round(card["spot"], 2),
        "net_fill": round(card["net_fill"], 2), "net_mid": round(card["net_mid"], 2),
        "max_loss": round(card["max_loss"], 2), "ev": round(card["ev"], 2), "ev_per_risk": round(card["ev_per_risk"], 4),
        "p_profit": round(card["p_profit"], 4), "thin_edge": card["thin_edge"],
        "implied_pct": round(card["implied_pct"], 2), "expected_pct": round(card["expected_pct"], 2),
        "take_profit_limit": round(p["take_profit"]["limit"], 2), "take_profit_pnl": round(p["take_profit"]["pnl"], 2),
        "take_profit_text": p["take_profit"]["text"],
        "flat_band": f"{p['no_movement']['band'][0]:.2f}-{p['no_movement']['band'][1]:.2f}",
        "check_time": p["check"], "final_exit": p["last_exit"], "hold_allowed": p["hold"]["allowed"],
        "hold_reason": p["hold"].get("reason", ""), "plan_lines": json.dumps(p["lines"]),
        "leg_quotes": json.dumps([{k: l[k] for k in ("qty", "kind", "strike", "bid", "ask")} for l in card["legs"]]),
        "reaction_close": None, "reaction_move_pct": None,
    }


def append(path: Path, cards: list[dict], scan_time: str) -> int:
    if not cards:
        return 0
    df = load(path)
    new = pd.DataFrame([row(c, scan_time) for c in cards], columns=COLS)
    out = new if df.empty else pd.concat([df, new.astype(str)], ignore_index=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    out.to_csv(path, index=False)
    return len(new)


def fill_outcomes(path: Path, provider, now: pd.Timestamp, log=lambda m: None) -> int:
    """For picks whose reaction session has closed: the stock's close that day and its move vs the scan price."""
    from core import trading_calendar as tc
    from providers.base import DataError
    df = load(path)
    if df.empty:
        return 0
    todo = df[df["reaction_close"].isna() | (df["reaction_close"] == "")]
    filled = 0
    for tkr, grp in todo.groupby("ticker"):
        due = [i for i, r in grp.iterrows() if tc.session_close(r["reaction_date"]) <= now]
        if not due:
            continue
        start = min(pd.Timestamp(df.loc[i, "reaction_date"]) for i in due) - pd.Timedelta(days=7)
        try:
            px = provider.history(tkr, start, now.tz_localize(None).normalize() + pd.Timedelta(days=1))
        except DataError as e:
            log(f"  picks: {tkr} outcome unavailable ({e})")
            continue
        for i in due:
            d = pd.Timestamp(df.loc[i, "reaction_date"])
            if d in px.index:
                c = float(px.loc[d, "Close"])
                df.loc[i, "reaction_close"] = f"{c:.2f}"
                df.loc[i, "reaction_move_pct"] = f"{(c / float(df.loc[i, 'spot']) - 1) * 100:.2f}"
                filled += 1
    if filled:
        df.to_csv(path, index=False)
    return filled

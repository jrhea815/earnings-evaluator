"""Trades you took ("Take a Trade"): storage, marking to market, and the game plan that updates with each mark.

Nothing here places orders. A position is your own record of a trade you placed at your broker.

Storage sits behind PositionStore so a cloud database can replace the JSON file later. For now:
data/positions.json, written by the app when it runs on your PC and re-marked by the scanner.
"""
from __future__ import annotations

import json
import math
import uuid
from pathlib import Path

import numpy as np
import pandas as pd

from core import trading_calendar as tc
from core.pricing import quote

OPEN, CLOSED = "open", "closed"


# ---------------------------------------------------------------- storage
class PositionStore:
    def load(self) -> list[dict]:
        raise NotImplementedError

    def save(self, positions: list[dict]) -> None:
        raise NotImplementedError

    def add(self, pos: dict) -> None:
        ps = self.load()
        ps.append(pos)
        self.save(ps)

    def update(self, pid: str, **kw) -> dict | None:
        ps = self.load()
        for p in ps:
            if p["id"] == pid:
                p.update(kw)
                self.save(ps)
                return p
        return None


class JsonFileStore(PositionStore):
    def __init__(self, path: Path):
        self.path = Path(path)

    def load(self) -> list[dict]:
        if not self.path.exists():
            return []
        try:
            return json.loads(self.path.read_text(encoding="utf-8")) or []
        except (ValueError, OSError):
            return []

    def save(self, positions: list[dict]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(positions, indent=1, default=str), encoding="utf-8")
        tmp.replace(self.path)


# ---------------------------------------------------------------- creating
def new_position(t: dict, res: dict, contracts: int, entry_net: float, now, target: float | None = None,
                 loss_limit: float | None = None, notes: str = "", levels: list | None = None) -> dict:
    """t: a trade dict from the snapshot. entry_net: what you actually paid (+) or received (−) per contract, $."""
    rep = res.get("report") or {}
    legs = [{k: l.get(k) for k in ("qty", "kind", "strike", "bid", "ask", "mid", "iv")} for l in t.get("legs_detail") or []]
    width_loss = _max_loss(legs, entry_net)
    return {
        "id": uuid.uuid4().hex[:10], "opened_at": pd.Timestamp(now).isoformat(), "status": OPEN,
        "ticker": res["ticker"], "company": res.get("company", ""), "mode": t["mode"], "structure": t["structure"],
        "legs_text": t["legs"], "legs": legs, "expiry": res.get("expiry1"), "contracts": int(contracts),
        "entry_net": float(entry_net), "entry_spot": res.get("spot"), "model_net_fill": t.get("net_fill"),
        "model_ev_fill": t.get("ev_fill"), "max_loss": width_loss, "breakevens": t.get("breakevens"),
        "report_date": rep.get("report_date"), "session": rep.get("assumed_session"),
        "reaction_date": rep.get("reaction_date"), "enter_by": res.get("enter_by"),
        "target": target, "loss_limit": loss_limit, "notes": notes, "levels": levels or [],
        "marks": [], "closed_at": None, "close_net": None, "close_reason": None, "realized": None,
    }


def _max_loss(legs: list[dict], entry_net: float, commission: float = 0.65) -> float:
    """Worst case at expiry per contract for your actual entry, including commissions both ways."""
    strikes = sorted({float(l["strike"]) for l in legs})
    if not strikes:
        return float("nan")
    knots = np.array([0.0] + strikes + [strikes[-1] * 3])
    pay = np.zeros_like(knots)
    for l in legs:
        k = float(l["strike"])
        intrinsic = np.maximum(knots - k, 0) if l["kind"] == "C" else np.maximum(k - knots, 0)
        pay += int(l["qty"]) * intrinsic * 100
    pnl = pay - entry_net - commission * len(legs) * 2
    return float(max(-pnl.min(), 0.0))     # defined-risk structures only, so the worst case sits at a knot


# ---------------------------------------------------------------- marking
def mark(pos: dict, provider, now, fill_share: float = 0.5, commission: float = 0.65) -> dict:
    """Value the position now from live quotes. Closing at your fill: sell longs below mid, buy shorts above mid."""
    from providers.base import DataError
    now = pd.Timestamp(now).tz_convert(tc.ET)
    exp_close = tc.session_close(pos["expiry"]) if pos.get("expiry") else None
    comm = commission * len(pos["legs"]) * 2
    try:
        spot = float(provider.spot(pos["ticker"]))
    except DataError as e:
        return {"at": now.isoformat(), "method": "unavailable", "error": str(e)}
    if exp_close is not None and now >= exp_close:
        val = sum(int(l["qty"]) * (max(spot - float(l["strike"]), 0) if l["kind"] == "C"
                                   else max(float(l["strike"]) - spot, 0)) for l in pos["legs"]) * 100
        pnl = val - pos["entry_net"] - comm
        return {"at": now.isoformat(), "method": "expired (intrinsic at last price)", "spot": spot,
                "value_mid": val, "value_fill": val, "pnl_per": pnl, "pnl_total": pnl * pos["contracts"], "stale": False}
    try:
        calls, puts = provider.chain(pos["ticker"], pos["expiry"])
    except DataError as e:
        return {"at": now.isoformat(), "method": "unavailable", "spot": spot, "error": str(e)}
    legs_now, stale = [], False
    v_mid = v_fill = 0.0
    for l in pos["legs"]:
        df = calls if l["kind"] == "C" else puts
        row = df.loc[df["strike"] == float(l["strike"])]
        if row.empty:
            return {"at": now.isoformat(), "method": "unavailable", "spot": spot,
                    "error": f"strike {l['strike']:g}{l['kind']} not in today's chain"}
        q = quote(row["bid"].iloc[0], row["ask"].iloc[0], row["lastPrice"].iloc[0])
        stale = stale or q["stale"]
        half = 0 if q["stale"] else (q["ask"] - q["bid"]) / 2
        qty = int(l["qty"])
        close_px = q["mid"] - fill_share * half if qty > 0 else q["mid"] + fill_share * half
        v_mid += qty * q["mid"] * 100
        v_fill += qty * close_px * 100
        legs_now.append({"strike": l["strike"], "kind": l["kind"], "qty": qty, "bid": q["bid"], "ask": q["ask"],
                         "mid": q["mid"], "stale": q["stale"]})
    pnl = v_fill - pos["entry_net"] - comm
    open_now = tc.market_open(now)
    method = "live quotes" if open_now and not stale else ("stale quotes (market closed)" if not open_now else "stale quotes")
    return {"at": now.isoformat(), "method": method, "spot": spot, "value_mid": v_mid, "value_fill": v_fill,
            "pnl_per": pnl, "pnl_total": pnl * pos["contracts"], "stale": stale or not open_now, "legs": legs_now}


def add_mark(pos: dict, m: dict, keep: int = 60) -> dict:
    pos = dict(pos)
    pos["marks"] = (list(pos.get("marks") or []) + [m])[-keep:]
    return pos


def last_mark(pos: dict) -> dict | None:
    good = [m for m in pos.get("marks") or [] if m.get("method") != "unavailable"]
    return good[-1] if good else None


def close_position(pos: dict, close_net: float, now, reason: str, commission: float = 0.65) -> dict:
    """close_net: what you received (+) or paid (−) per contract to close, $."""
    pos = dict(pos)
    comm = commission * len(pos["legs"]) * 2
    pos.update(status=CLOSED, closed_at=pd.Timestamp(now).isoformat(), close_net=float(close_net), close_reason=reason,
               realized=(float(close_net) - pos["entry_net"] - comm) * pos["contracts"])
    return pos


# ---------------------------------------------------------------- game plan
def phase(pos: dict, now) -> str:
    now = pd.Timestamp(now).tz_convert(tc.ET)
    if pos.get("status") == CLOSED:
        return "closed"
    exp_close = tc.session_close(pos["expiry"]) if pos.get("expiry") else None
    react_close = tc.session_close(pos["reaction_date"]) if pos.get("reaction_date") else None
    react_open = react_close.normalize() + pd.Timedelta(hours=9, minutes=30) if react_close is not None else None
    if exp_close is not None and now >= exp_close:
        return "expired"
    if react_close is not None and now >= react_close:
        return "after reaction"
    if react_open is not None and now >= react_open:
        return "reaction day"
    return "before report"


def game_plan(pos: dict, now) -> dict:
    """Headline plus rule lines from the latest mark, the plan you set, and the calendar."""
    ph = phase(pos, now)
    m = last_mark(pos)
    lines, alerts = [], []
    tgt, lim = pos.get("target"), pos.get("loss_limit")
    pnl = m.get("pnl_total") if m else None
    react = pos.get("reaction_date")
    if ph == "before report":
        head = f"Holding into the report ({pos.get('report_date')} {pos.get('session') or ''}). Plan: exit at the {react} close."
        lines.append("Before the report, implied volatility usually rises, so credit trades often show a small paper "
                     "loss and debit trades a small gain. That is expected and is not a signal.")
    elif ph == "reaction day":
        head = f"Reaction day: the plan exits by today's close ({tc.session_close(react).strftime('%I:%M %p ET').lstrip('0')})."
    elif ph == "after reaction":
        head = "The reaction close has passed: the plan's time stop says close. Holding to expiry keeps gap and pin risk."
        alerts.append("time stop passed")
    elif ph == "expired":
        head = "Expired. Record how you closed it (or that it expired) to settle it."
        alerts.append("expired")
    else:
        head = f"Closed: realized {pos.get('realized'):+,.0f}." if pos.get("realized") is not None else "Closed."
    if m and pnl is not None and ph != "closed":
        if tgt and pnl >= tgt:
            alerts.append("target reached")
            lines.append(f"Profit target reached: {pnl:+,.0f} vs your target of +{tgt:,.0f}. Your plan says take it.")
        elif tgt:
            lines.append(f"P&L {pnl:+,.0f} at your fill; target +{tgt:,.0f} is {tgt - pnl:,.0f} away.")
        if lim and pnl <= -abs(lim):
            alerts.append("loss limit reached")
            lines.append(f"Loss limit reached: {pnl:+,.0f} vs your limit of −{abs(lim):,.0f}. Your plan says close.")
        if m.get("stale"):
            lines.append(f"These marks use {m['method']}; re-check during market hours.")
        sp = m.get("spot")
        if sp and pos.get("entry_spot"):
            lines.append(f"Stock {sp:,.2f}, {(sp / pos['entry_spot'] - 1) * 100:+.1f}% since you opened.")
        shorts = [l for l in pos["legs"] if int(l["qty"]) < 0]
        for l in shorts:
            k = float(l["strike"])
            side = "put" if l["kind"] == "P" else "call"
            itm = (sp < k) if side == "put" else (sp > k)
            lines.append(f"Short {k:g} {side}: {'in the money' if itm else 'out of the money'}, "
                         f"{abs(sp / k - 1) * 100:.1f}% {'past' if itm else 'away'}.")
        for row in pos.get("levels") or []:
            if row["label"] == "break even" and row.get("low_price") and row.get("high_price"):
                inside = row["low_price"] <= sp <= row["high_price"]
                lines.append(f"Reaction-day break-even band {row['low_price']:,.2f} to {row['high_price']:,.2f}: "
                             f"stock is {'inside' if inside else 'outside'}.")
    elif ph != "closed":
        lines.append("No mark yet. The next scan (or Refresh marks) prices it from live quotes.")
    return {"phase": ph, "headline": head, "lines": lines, "alerts": alerts, "mark": m}

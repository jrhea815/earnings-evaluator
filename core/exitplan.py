"""The exit plan every card carries before entry: real dates, ET clock times, option prices and stock prices.

Rules applied to the model's numbers and the chart levels, never advice. Everything is priced with the same model
as the EV (value at a close after the IV crush, fills both ways, commissions).

"No movement" means opposite things for bought and sold premium: get out of a debit spread or straddle, take the
win on a condor.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from core import chart as chartmod
from core import trading_calendar as tc
from core.evaluate import commissions, exit_cost, value_after_crush
from core.structures import CALL_SPREAD, CONDOR, PUT_SPREAD, STRADDLE, STRANGLE, Structure

GAP_NOTE = "Options don't trade overnight. No stop protects against the gap, so size for the max loss."
HOLD_NOTE = "EV assumes the reaction-day exit. Holding longer is outside that estimate."


# ---------------------------------------------------------------- times
def at(day, hhmm: str) -> pd.Timestamp:
    h, m = map(int, hhmm.split(":"))
    return pd.Timestamp(tc.to_date(day)).tz_localize(tc.ET) + pd.Timedelta(hours=h, minutes=m)


def schedule(reaction_date, expiry, cfg) -> dict:
    """Place the target at 9:45, check at 11:00, out 15 minutes before the close. On a half day the check moves
    to at most 2 hours before the close. A valid hold gets one more session, which must come before expiration day.
    """
    R = tc.session_on_or_after(reaction_date)
    close = tc.session_close(R)
    exp_day = tc.session_on_or_before(expiry)
    place = min(at(R, cfg.place_time), close - pd.Timedelta(minutes=cfg.check_before_close_min + 15))
    check = min(at(R, cfg.check_time), close - pd.Timedelta(minutes=cfg.check_before_close_min))
    final = close - pd.Timedelta(minutes=cfg.exit_before_close_min)
    nxt = tc.next_session(R)
    hold_ok = nxt < exp_day                 # at least one full session before expiration day
    hold_final = tc.session_close(nxt) - pd.Timedelta(minutes=cfg.exit_before_close_min) if hold_ok else None
    return {"reaction_day": R, "place": place, "check": check, "final": final, "next_session": nxt,
            "hold_possible": hold_ok, "hold_final": hold_final, "expiry_day": exp_day}


def fmt_time(t: pd.Timestamp, with_day: bool = True) -> str:
    t = pd.Timestamp(t).tz_convert(tc.ET)
    clock = t.strftime("%I:%M %p").lstrip("0")
    return f"{t:%a %b} {t.day} {clock}" if with_day else clock


def money(x: float, sign: bool = False) -> str:
    s = f"${abs(x):,.2f}" if abs(x) < 1000 else f"${abs(x):,.0f}"
    return (("+" if x >= 0 else "−") + s) if sign else (("−" if x < 0 else "") + s)


def usd0(x: float, sign: bool = False) -> str:
    s = f"${abs(x):,.0f}"
    return (("+" if x >= 0 else "−") + s) if sign else (("−" if x < 0 else "") + s)


# ---------------------------------------------------------------- take profit
def target_pnl(st: Structure, ev: dict, cfg) -> tuple[float, str]:
    """Default target P&L ($ per contract), capped at 80% of the best reaction-close P&L within the 5th-95th
    percentile of simulated moves. Returns (target, how it was set)."""
    if st.name == CONDOR:
        base, how = -ev["net_fill"] * cfg.tp_condor, f"{cfg.tp_condor:.0%} of the credit"
    elif st.name in (CALL_SPREAD, PUT_SPREAD):
        base, how = ev["max_profit"] * cfg.tp_debit_spread, f"{cfg.tp_debit_spread:.0%} of max profit"
    else:
        base, how = ev["net_fill"] * cfg.tp_long_vol, f"{cfg.tp_long_vol:.0%} of the debit"
    cap = cfg.tp_cap * ev["best_pnl_5_95"]
    if math.isfinite(cap) and cap < base:
        return cap, f"capped at {cfg.tp_cap:.0%} of the best modeled reaction-close result " \
                    f"({usd0(ev['best_pnl_5_95'], True)})"
    return base, how


def stock_zone(S: np.ndarray, pnl: np.ndarray, target: float) -> list[tuple[float | None, float | None]]:
    """Stock price intervals where P&L >= target. None = open-ended (beyond the grid)."""
    ok = pnl >= target
    out, i, n = [], 0, len(S)
    while i < n:
        if ok[i]:
            j = i
            while j + 1 < n and ok[j + 1]:
                j += 1
            out.append((None if i == 0 else float(S[i]), None if j == n - 1 else float(S[j])))
            i = j + 1
        else:
            i += 1
    return out


def zone_text(zones) -> str:
    parts = []
    for lo, hi in zones:
        if lo is None and hi is None:
            parts.append("any price")
        elif lo is None:
            parts.append(f"at or below {money(hi)}")
        elif hi is None:
            parts.append(f"at or above {money(lo)}")
        else:
            parts.append(f"between {money(lo)} and {money(hi)}")
    return " or ".join(parts) if parts else "a move the model doesn't reach"


def take_profit(st: Structure, ev: dict, curve: dict, cfg) -> dict:
    tgt, how = target_pnl(st, ev, cfg)
    close_value = tgt + ev["net_fill"] + ev["commissions"]      # position value at the exit fill, $ per contract
    zones = stock_zone(curve["S"], curve["pnl"], tgt)
    if close_value >= 0:
        verb, price = "Sell at", close_value / 100
        order = f"Sell at {money(price)} or better"
    else:
        verb, price = "Buy back at", -close_value / 100
        order = f"Buy back at {money(price)} or less"
    return {"pnl": tgt, "how": how, "limit": price, "verb": verb, "zones": zones,
            "text": f"{order} ({usd0(tgt, True)}). Needs the stock {zone_text(zones)}."}


# ---------------------------------------------------------------- bounce hold
def bounce_hold(direction: int, spot: float, ch: dict, value_at, sched: dict, sim_band: tuple[float, float], cfg,
                time_left: float) -> dict:
    """May a debit spread be held past the reaction day for a bounce off a hard level? All four must hold:

    1. A hard level on the adverse side, named with its price, inside the 5th-95th percentile of simulated moves.
    2. Confirmation: two 30-minute closes in a row on the right side (checked by you; none by 11:00 = out).
    3. Worth it: at the next session's close, (value at target - value at the level) >= 1.5 x (value at the level -
       value at the stop), the stop 0.25 ATR beyond the level. Includes the extra day of time decay.
    4. At least one full session before expiration day.

    direction: +1 for a call spread (support below), -1 for a put spread (resistance above).
    value_at(S, time_left) -> position mid value ($ per contract).
    """
    side = "support" if direction == 1 else "resistance"
    out = {"allowed": False, "reason": "", "level": None, "target": None, "stop": None, "gain": None, "loss": None}
    if ch.get("status") != "ok":
        out["reason"] = "no chart"
        return out
    lv = chartmod.next_hard(ch, spot, -direction)
    if lv is None:
        soft = chartmod.next_level(ch, spot, -direction)
        out["reason"] = (f"no hard {side} on that side (the nearest, {soft['label']} {money(soft['price'])}, is not hard)"
                         if soft else f"no hard {side} on that side")
        return out
    out["level"] = lv
    lo, hi = sim_band
    if not (spot * (1 + lo / 100) <= lv["price"] <= spot * (1 + hi / 100)):
        out["reason"] = f"hard {side} {money(lv['price'])} is outside the 5th-95th percentile of modeled moves"
        return out
    if not sched["hold_possible"]:
        out["reason"] = "expiration is too close: no full session left before expiration day"
        return out
    tgt = chartmod.next_level(ch, lv["price"], direction)
    if tgt is None:
        out["reason"] = f"no level beyond the {side} to aim the bounce at"
        return out
    stop = lv["price"] - direction * cfg.stop_atr * ch["atr"]
    days = (tc.to_date(sched["next_session"]) - tc.to_date(sched["reaction_day"])).days
    tl_next = max(time_left - days / 365, 0.0)
    v_level = float(value_at(lv["price"], time_left))
    v_tgt = float(value_at(tgt["price"], tl_next))
    v_stop = float(value_at(stop, tl_next))
    gain, loss = v_tgt - v_level, v_level - v_stop
    out.update(target=tgt, stop=stop, gain=gain, loss=loss)
    if loss <= 0 or gain < cfg.min_gain_loss * loss:
        out["reason"] = (f"not worth it: gain {usd0(gain)} vs loss {usd0(loss)} by the next close "
                         f"(needs at least {cfg.min_gain_loss:g} to 1)")
        return out
    out["allowed"] = True
    return out


# ---------------------------------------------------------------- the whole plan
def build(st: Structure, ev: dict, ch: dict, ctx: dict, cfg) -> dict:
    """ctx: spot, implied_move (fraction), reaction_date, expiry, T1, time_left, event_var, r, q, curve, chart_check.

    Returns the plan's numbers and the card lines (label, text) in order.
    """
    spot, em = ctx["spot"], ctx["implied_move"]
    sched = schedule(ctx["reaction_date"], ctx["expiry"], cfg)
    tp = take_profit(st, ev, ctx["curve"], cfg)
    band = (spot * (1 - cfg.flat_share * em), spot * (1 + cfg.flat_share * em))
    chk, fin = fmt_time(sched["check"], False), fmt_time(sched["final"])

    def value_at(S, tl):
        v = value_after_crush(st, np.array([S]), ctx["T1"], tl, ctx["event_var"], ctx["r"], ctx.get("q", 0.0),
                              cfg.crush_floor_var)
        return v[0] if v is not None else float("nan")

    lines = [("Take profit", f"{tp['text']} Place it at {fmt_time(sched['place'], False)}.")]
    hold = {"allowed": False, "reason": ""}
    flat_txt = f"Stock between {money(band[0])} and {money(band[1])} at {chk}"
    if st.name == CONDOR:
        flat_action = "take profit"
        lines.append(("No movement", f"{flat_txt}: this is the win. Keep the take-profit order working; if it hasn't "
                                     f"filled, close at the final exit."))
        cc = ctx.get("chart_check") or {}
        s, r = cc.get("support"), cc.get("resistance")
        if s and r:
            lines.append(("Moved against", f"Hold only while a hard level stands between the stock and the short "
                                           f"strike: support {money(s['price'])} on the put side, resistance "
                                           f"{money(r['price'])} on the call side. Get out on a 30-minute close beyond "
                                           f"that level."))
        hold["reason"] = "condors are not held past the reaction day"
        lines.append(("Final exit", f"{fin}."))
    else:
        flat_action = "get out"
        lines.append(("No movement", f"{flat_txt}: get out."))
        if st.name in (CALL_SPREAD, PUT_SPREAD):
            d = 1 if st.name == CALL_SPREAD else -1
            zone = tp["zones"][0] if tp["zones"] else (None, None)
            tgt_px = (zone[0] if d == 1 else zone[1]) or spot * (1 + d * em)
            stall = chartmod.hard_between(ch, spot, tgt_px) if ch.get("status") == "ok" else []
            stall_lv = min(stall, key=lambda l: abs(l["price"] - spot)) if stall else None
            lines.append(("Moved my way", "Take profit at the target." + (
                f" If the stock stalls at the {stall_lv['label']} ({money(stall_lv['price'])}) first, take what's "
                f"there." if stall_lv else "")))
            hold = bounce_hold(d, spot, ch, value_at, sched, (ev["sim_p5"], ev["sim_p95"]), cfg, ctx["time_left"])
            if hold["allowed"]:
                lv, tg = hold["level"], hold["target"]
                word, verb, cross = ("drops", "above", "below") if d == 1 else ("rises", "below", "above")
                lines.append(("Hold only if", f"It {word} to the {lv['label']} ({money(lv['price'])}) and bounces: two "
                                              f"30-min closes {verb} it. Target {money(tg['price'])}. Out on a 30-min "
                                              f"close {cross} {money(hold['stop'])}. No confirmation by {chk}: get out."))
            else:
                lines.append(("Moved against", f"Get out by {chk}. Don't hold this one: {hold['reason']}."))
        else:
            lines.append(("Moved my way", "Take profit at the target, on either side. If the stock stalls at a hard "
                                          "level first, take what's there."))
            hold["reason"] = "straddles and strangles have no bounce hold"
        final = f"{fin}."
        if hold.get("allowed"):
            final += f" If holding for the bounce, {fmt_time(sched['hold_final'])}."
        lines.append(("Final exit", final))

    notes = [GAP_NOTE] + ([HOLD_NOTE] if hold.get("allowed") else [])
    times = [sched["place"], sched["check"], sched["final"]] + ([sched["hold_final"]] if hold.get("allowed") else [])
    return {"take_profit": tp, "no_movement": {"band": list(band), "action": flat_action, "at": sched["check"]},
            "hold": {k: v for k, v in hold.items()}, "schedule": sched, "times": times,
            "final_exit": sched["final"], "last_exit": times[-1], "lines": lines, "notes": notes,
            "reaction_day": sched["reaction_day"]}

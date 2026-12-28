"""Option structures built from a chain: strikes, legs, fills and expiry payoff. Defined risk only."""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from core.pricing import implied_vol, quote

IV_CRUSH, BIG_MOVE, DIRECTIONAL = "IV Crush", "Big Move", "Directional"
CONDOR, STRADDLE, STRANGLE = "Iron condor", "Long straddle", "Long strangle"
CALL_SPREAD, PUT_SPREAD = "Call debit spread", "Put debit spread"
MODE = {CONDOR: IV_CRUSH, STRADDLE: BIG_MOVE, STRANGLE: BIG_MOVE, CALL_SPREAD: DIRECTIONAL, PUT_SPREAD: DIRECTIONAL}


@dataclass
class Leg:
    qty: int                 # +1 long, -1 short
    kind: str                # "C" or "P"
    strike: float
    bid: float
    ask: float
    mid: float
    stale: bool
    iv: float = float("nan")
    oi: int = 0

    def price(self, basis: str = "mid", fill_share: float = 0.5) -> float:
        """Price paid (long) or received (short) per share.

        mid: midpoint. fill: mid worsened by fill_share of the half-spread. natural: cross the whole spread.
        """
        if basis == "mid" or self.stale:
            return self.mid
        half = (self.ask - self.bid) / 2
        share = 1.0 if basis == "natural" else fill_share
        return self.mid + share * half if self.qty > 0 else self.mid - share * half

    def label(self) -> str:
        return f"{'+' if self.qty > 0 else '-'}{self.strike:g}{self.kind}"


@dataclass
class Structure:
    name: str
    mode: str
    wins_on: str
    legs: list[Leg]
    note: str = ""
    extra: dict = field(default_factory=dict)

    @property
    def stale(self) -> bool:
        return any(l.stale for l in self.legs)

    def describe(self) -> str:
        return "  ".join(l.label() for l in self.legs)

    def net(self, basis: str = "mid", fill_share: float = 0.5) -> float:
        """Per contract ($). Positive = debit paid, negative = credit received."""
        return sum(l.qty * l.price(basis, fill_share) for l in self.legs) * 100

    def payoff_at_expiry(self, S, basis: str = "mid", fill_share: float = 0.5) -> np.ndarray:
        """P&L per contract at expiry, before commissions."""
        S = np.asarray(S, dtype=float)
        total = np.zeros_like(S)
        for l in self.legs:
            intrinsic = np.maximum(S - l.strike, 0) if l.kind == "C" else np.maximum(l.strike - S, 0)
            total += l.qty * intrinsic
        return total * 100 - self.net(basis, fill_share)

    def unlimited_upside(self) -> bool:
        return sum(l.qty for l in self.legs if l.kind == "C") > 0

    def extremes(self, basis: str = "mid", fill_share: float = 0.5) -> tuple[float, float]:
        """(max loss as a positive $, max profit or inf), at expiry, before commissions."""
        knots = np.array(sorted({0.0, *[l.strike for l in self.legs], max(l.strike for l in self.legs) * 3}))
        vals = self.payoff_at_expiry(knots, basis, fill_share)
        max_profit = float("inf") if self.unlimited_upside() else float(vals.max())
        return float(-vals.min()), max_profit

    def breakevens(self, basis: str = "mid", fill_share: float = 0.5) -> list[float]:
        hi = max(l.strike for l in self.legs) * 3
        knots = np.array(sorted({0.0, hi, *[l.strike for l in self.legs]}))
        vals = self.payoff_at_expiry(knots, basis, fill_share)
        out = []
        for a, b, va, vb in zip(knots[:-1], knots[1:], vals[:-1], vals[1:]):
            if va == 0 and a > 0:
                out.append(float(a))
            elif va * vb < 0:
                out.append(float(a + (b - a) * va / (va - vb)))
        return out


def has_naked_short(legs: list[Leg]) -> bool:
    """True if, for calls or puts, short contracts outnumber long ones (same expiry).

    Any long of the same type caps a short's risk: a vertical spread is defined risk whichever leg is nearer.
    """
    for kind in ("C", "P"):
        short = sum(-l.qty for l in legs if l.kind == kind and l.qty < 0)
        long = sum(l.qty for l in legs if l.kind == kind and l.qty > 0)
        if short > long:
            return True
    return False


# ---------------------------------------------------------------- building from a chain
def pick_strike(strikes, target, beyond=None, direction: int = 1):
    """Strike nearest `target`; if `beyond` is given it must be strictly past it in `direction`."""
    pool = [k for k in strikes if beyond is None or (k - beyond) * direction > 0]
    return min(pool, key=lambda k: abs(k - target)) if pool else None


def make_leg(chain: pd.DataFrame, kind: str, strike: float, qty: int, spot: float, T: float, r: float,
             q: float = 0.0) -> Leg | None:
    rows = chain.loc[chain["strike"] == strike]
    if rows.empty:
        return None
    row = rows.iloc[0]
    qt = quote(row.get("bid"), row.get("ask"), row.get("lastPrice"))
    if not (qt["mid"] > 0):
        return None
    iv = implied_vol(qt["mid"], spot, strike, T, r, kind, q)
    oi = row.get("openInterest")
    return Leg(qty, kind, float(strike), qt["bid"], qt["ask"], qt["mid"], qt["stale"], iv,
               int(0 if oi is None or pd.isna(oi) else oi))


def candidates(ratio: float | None, p_up: float | None, cfg) -> list[str]:
    """Structures worth pricing, from the spec's table (none if nothing applies)."""
    ok = lambda x: x is not None and not (isinstance(x, float) and math.isnan(x))
    out = []
    if ok(ratio) and ratio > cfg.rich_ratio:
        out.append(CONDOR)
    if ok(ratio) and ratio < cfg.cheap_ratio:
        out += [STRADDLE, STRANGLE]
    if ok(p_up) and p_up >= cfg.up_lean:
        out.append(CALL_SPREAD)
    if ok(p_up) and p_up <= cfg.down_lean:
        out.append(PUT_SPREAD)
    return out


def build_structures(calls: pd.DataFrame, puts: pd.DataFrame, spot: float, implied_move: float, T: float, r: float,
                     cfg, names: list[str], q: float = 0.0) -> tuple[list[Structure], list[str]]:
    """The requested structures on one expiry. implied_move is a fraction (0.116 = 11.6%).

    Returns (structures, problems). A structure is dropped if a leg has no live bid and ask (never a last price),
    if a strike is missing, or if it would hold a naked short.
    """
    cs, ps = sorted(calls["strike"]), sorted(puts["strike"])
    atm = pick_strike(sorted(set(cs) & set(ps)), spot)
    em = implied_move
    if atm is None or not em or math.isnan(em) or em <= 0:
        return [], ["no at-the-money strike or no implied move"]

    def k_call(mult, beyond=None):
        return pick_strike(cs, spot * (1 + mult * em), beyond if beyond is not None else atm, 1)

    def k_put(mult, beyond=None):
        return pick_strike(ps, spot * (1 - mult * em), beyond if beyond is not None else atm, -1)

    plans = []
    if CONDOR in names:
        sc, sp = k_call(cfg.short_mult), k_put(cfg.short_mult)
        seen = set()
        narrow_c = min((k for k in cs if sc and k > sc), default=None)    # the next strike out
        narrow_p = max((k for k in ps if sp and k < sp), default=None)
        for wm in cfg.wing_mults:
            if wm <= 0:
                wc, wp, note = narrow_c, narrow_p, "narrow wings"
            else:                                   # always at least one strike past the narrow wing
                wc = k_call(cfg.short_mult + wm, narrow_c) if narrow_c else None
                wp = k_put(cfg.short_mult + wm, narrow_p) if narrow_p else None
                note = f"wings {wm:g}x further"
            if (wc, wp) in seen:
                continue
            seen.add((wc, wp))
            plans.append((CONDOR, [(1, "P", wp), (-1, "P", sp), (-1, "C", sc), (1, "C", wc)], note))
    if STRADDLE in names:
        plans.append((STRADDLE, [(1, "C", atm), (1, "P", atm)], ""))
    if STRANGLE in names:
        plans.append((STRANGLE, [(1, "C", k_call(cfg.strangle_mult)), (1, "P", k_put(cfg.strangle_mult))],
                      f"{cfg.strangle_mult:g}x out"))
    if CALL_SPREAD in names:
        plans.append((CALL_SPREAD, [(1, "C", atm), (-1, "C", k_call(cfg.short_mult))], ""))
    if PUT_SPREAD in names:
        plans.append((PUT_SPREAD, [(1, "P", atm), (-1, "P", k_put(cfg.short_mult))], ""))

    out, problems = [], []
    for name, raw, note in plans:
        if any(k is None for _, _, k in raw):
            problems.append(f"{name}: no strike where it belongs")
            continue
        legs = [make_leg(calls if t == "C" else puts, t, k, qty, spot, T, r, q) for qty, t, k in raw]
        if any(l is None for l in legs):
            problems.append(f"{name}: a leg has no quote")
            continue
        if any(l.stale for l in legs):
            problems.append(f"{name}: a leg has no live bid and ask")
            continue
        if has_naked_short(legs):
            continue
        st = Structure(name, MODE[name], "", legs, note)
        net = st.net("mid")
        if (name == CONDOR and net >= 0) or (name != CONDOR and net <= 0):   # quotes that make no sense
            problems.append(f"{name}: quotes don't make sense")
            continue
        out.append(st)
    return out, problems

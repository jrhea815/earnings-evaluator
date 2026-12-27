"""Option structures built from a chain: strikes, legs, fills and expiry payoff. Defined risk only."""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from core.pricing import implied_vol, quote

IV_CRUSH, BIG_MOVE, DIRECTIONAL = "IV Crush", "Big Move", "Directional"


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


def build_structures(calls: pd.DataFrame, puts: pd.DataFrame, spot: float, implied_move: float, T: float, r: float,
                     settings, p_up: float | None = None, q: float = 0.0) -> list[Structure]:
    """Every structure the spec allows, for one expiry. implied_move is a fraction (0.116 = 11.6%).

    IV Crush: iron condor (two wing widths), iron butterfly.
    Big Move: long straddle, long strangle, reverse iron condor.
    Directional (only when P(up) >= up_lean or <= down_lean): call or put debit spread.
    """
    cs, ps = sorted(calls["strike"]), sorted(puts["strike"])
    atm = pick_strike(sorted(set(cs) & set(ps)), spot)
    em = implied_move
    if atm is None or not em or math.isnan(em) or em <= 0:
        return []

    def k_call(mult, beyond=None):
        return pick_strike(cs, spot * (1 + mult * em), beyond if beyond is not None else atm, 1)

    def k_put(mult, beyond=None):
        return pick_strike(ps, spot * (1 - mult * em), beyond if beyond is not None else atm, -1)

    s = settings
    sc, sp = k_call(s.short_mult), k_put(s.short_mult)
    plans = []
    # two wing widths side by side: the tightest available (first strike past each short) and wing_mult
    narrow_c = min((k for k in cs if sc and k > sc), default=None)
    narrow_p = max((k for k in ps if sp and k < sp), default=None)
    # the wide wing sits near wing_mult implied moves but always at least one strike past the narrow one
    wide_c = k_call(s.wing_mult, narrow_c) if narrow_c else None
    wide_p = k_put(s.wing_mult, narrow_p) if narrow_p else None
    seen = set()
    for wc, wp, note in ((narrow_c, narrow_p, "narrow wings"), (wide_c, wide_p, f"wings {s.wing_mult:g}x")):
        if (wc, wp) in seen:
            continue
        seen.add((wc, wp))
        plans.append(("Iron condor", IV_CRUSH, "Small move (stays in range)",
                      [(1, "P", wp), (-1, "P", sp), (-1, "C", sc), (1, "C", wc)], note))
    fc, fp = k_call(s.short_mult), k_put(s.short_mult)
    plans.append(("Iron butterfly", IV_CRUSH, "Very small move (pins near the strike)",
                  [(1, "P", fp), (-1, "P", atm), (-1, "C", atm), (1, "C", fc)], f"wings {s.short_mult:g}x"))
    plans.append(("Long straddle", BIG_MOVE, "Big move, either way", [(1, "C", atm), (1, "P", atm)], ""))
    plans.append(("Long strangle", BIG_MOVE, "Very big move, either way",
                  [(1, "C", k_call(s.strangle_mult)), (1, "P", k_put(s.strangle_mult))], f"{s.strangle_mult:g}x out"))
    ic, ip = k_call(s.strangle_mult), k_put(s.strangle_mult)
    oc = k_call(s.wing_mult, ic) if ic else None
    op = k_put(s.wing_mult, ip) if ip else None
    plans.append(("Reverse iron condor", BIG_MOVE, "Big move either way, capped",
                  [(-1, "P", op), (1, "P", ip), (1, "C", ic), (-1, "C", oc)], ""))
    if p_up is not None and not math.isnan(p_up):
        if p_up >= s.up_lean:
            plans.append(("Call debit spread", DIRECTIONAL, "Up move", [(1, "C", atm), (-1, "C", sc)], ""))
        elif p_up <= s.down_lean:
            plans.append(("Put debit spread", DIRECTIONAL, "Down move", [(1, "P", atm), (-1, "P", sp)], ""))

    out = []
    for name, mode, wins_on, raw, note in plans:
        if any(k is None for _, _, k in raw):
            continue
        legs = [make_leg(calls if t == "C" else puts, t, k, qty, spot, T, r, q) for qty, t, k in raw]
        if any(l is None for l in legs) or has_naked_short(legs):
            continue
        st = Structure(name, mode, wins_on, legs, note)
        credit = mode == IV_CRUSH
        net = st.net("mid")
        if (credit and net >= 0) or (not credit and net <= 0):   # quotes that make no sense
            continue
        out.append(st)
    return out

"""Liquidity tiers, cheap/rich labels, gates and ranking. No composite score: gates, then EV ÷ max loss."""
from __future__ import annotations

import math

import pandas as pd

from core.structures import BIG_MOVE, DIRECTIONAL, IV_CRUSH

GOOD, THIN, UNTRADEABLE = "Good", "Thin", "Untradeable"
MODES = (IV_CRUSH, BIG_MOVE)
CARD_KEYS = ("ticker", "company", "tier", "ratio", "ratio_label", "ratio_sameq", "ratio_sameq_label", "ratios_disagree",
             "implied_abs_pct", "expected_abs_pct", "straddle_pct", "p_exceed", "p_up", "n_moves", "enter_by",
             "report", "spot", "expiry1")


def _bad(x) -> bool:
    return x is None or (isinstance(x, float) and math.isnan(x))


def liquidity_tier(spread_pct, oi, s) -> str:
    """From ATM spread (% of mid) and ATM call + put open interest."""
    if _bad(spread_pct) or _bad(oi):
        return UNTRADEABLE
    if spread_pct <= s.good_max_spread and oi >= s.min_atm_oi:
        return GOOD
    if spread_pct <= s.thin_max_spread and oi >= s.min_atm_oi:
        return THIN
    return UNTRADEABLE


def price_label(ratio, s) -> str:
    if _bad(ratio):
        return "n/a"
    return "cheap" if ratio < s.cheap_ratio else "rich" if ratio > s.rich_ratio else "fair"


def ratios(implied_abs_pct, model_abs_pct, sameq_avg_abs_pct, s) -> dict:
    """Implied ÷ model expected move (the one that ranks), and implied ÷ plain same-quarter average."""
    r_model = implied_abs_pct / model_abs_pct if model_abs_pct and not _bad(model_abs_pct) else float("nan")
    r_sq = implied_abs_pct / sameq_avg_abs_pct if sameq_avg_abs_pct and not _bad(sameq_avg_abs_pct) else float("nan")
    lm, ls = price_label(r_model, s), price_label(r_sq, s)
    return {"ratio": r_model, "ratio_label": lm, "ratio_sameq": r_sq, "ratio_sameq_label": ls,
            "ratios_disagree": lm != "n/a" and ls != "n/a" and lm != ls}


# ---------------------------------------------------------------- gates
def _gates(mode: str, s, now) -> list[tuple[str, object]]:
    """(gate name, test(candidate) -> bool) in the order they are applied."""
    g = [
        ("data available", lambda c: not c.get("error")),
        (f"{s.min_moves}+ past moves", lambda c: (c.get("n_moves") or 0) >= s.min_moves and c.get("model_ok", False)),
        ("entry window open", lambda c: now is None or c.get("enter_by") is None or pd.Timestamp(c["enter_by"]) > now),
        ("liquidity", lambda c: s.show_untradeable or c.get("tier") != UNTRADEABLE),
    ]
    if mode == IV_CRUSH:
        g.append((f"rich (ratio > {s.rich_ratio:g})", lambda c: not _bad(c.get("ratio")) and c["ratio"] > s.rich_ratio))
    else:
        g.append((f"cheap (ratio < {s.cheap_ratio:g})", lambda c: not _bad(c.get("ratio")) and c["ratio"] < s.cheap_ratio))
        g.append((f"P(beat implied) > {s.big_move_min_p_exceed:.0%}",
                  lambda c: not _bad(c.get("p_exceed")) and c["p_exceed"] > s.big_move_min_p_exceed))
    g.append(("no stale legs", lambda c: any(not t["stale"] for t in _mode_trades(c, mode))))
    g.append(("EV > 0 at your fill", lambda c: bool(_eligible(c, mode))))
    return g


def _mode_trades(c: dict, mode: str) -> list[dict]:
    return [t for t in c.get("trades", []) if t["mode"] in (mode, DIRECTIONAL)]


def _eligible(c: dict, mode: str) -> list[dict]:
    return [t for t in _mode_trades(c, mode)
            if not t["stale"] and t["ev_fill"] > 0 and not _bad(t.get("ev_per_risk"))]


def rank(candidates: list[dict], s, now=None) -> dict:
    """Apply every gate per mode, count what each removed, and sort survivors by EV at the fill ÷ max loss.

    candidates: one dict per scanned ticker with n_moves, model_ok, tier, ratio, p_exceed, enter_by, error,
    and trades (outputs of evaluate.evaluate).
    """
    now = pd.Timestamp(now) if now is not None else None
    result = {"funnel": {}, "cards": {}, "status": {c["ticker"]: {} for c in candidates}}
    for mode in MODES:
        alive = list(candidates)
        funnel = [("scanned", len(alive))]
        for name, test in _gates(mode, s, now):
            keep = []
            for c in alive:
                ok = False
                try:
                    ok = bool(test(c))
                except Exception:
                    ok = False
                if ok:
                    keep.append(c)
                else:
                    result["status"][c["ticker"]][mode] = f"failed: {name}"
            funnel.append((name, len(keep)))
            alive = keep
        cards = []
        for c in alive:
            best = max(_eligible(c, mode), key=lambda t: t["ev_per_risk"])
            result["status"][c["ticker"]][mode] = "passed" + (" (thin liquidity)" if c.get("tier") == THIN else "")
            cards.append({**{k: c.get(k) for k in CARD_KEYS}, "trade": best, "mode": mode,
                          "reason": card_reason(c, best, mode)})
        cards.sort(key=lambda x: x["trade"]["ev_per_risk"], reverse=True)
        for i, card in enumerate(cards, 1):
            card["ev_rank"] = i
        result["funnel"][mode] = funnel
        result["cards"][mode] = cards
    return result


BY_EXPIRY, BY_EV = "Nearest expiration", "EV ÷ max loss"


def show_cards(cards: list[dict], n: int, order: str = BY_EXPIRY) -> list[dict]:
    """The n cards to show. Which cards always comes from the ranking (EV at the fill ÷ max loss); `order` only
    changes the display order: nearest option expiration first (then earliest report, then rank), or by rank."""
    top = sorted(cards, key=lambda c: c.get("ev_rank") or 0)[:n]
    if order == BY_EV:
        return top
    return sorted(top, key=lambda c: (str(c.get("expiry1") or "9999-12-31"),
                                      str((c.get("report") or {}).get("report_date") or "9999-12-31"),
                                      c.get("ev_rank") or 0))


def card_reason(c: dict, t: dict, mode: str) -> str:
    lab = "rich" if mode == IV_CRUSH else "cheap"
    return (f"Options imply ±{c['implied_abs_pct']:.1f}% against a modeled {c['expected_abs_pct']:.1f}% "
            f"(ratio {c['ratio']:.2f}, {lab}), and the {t['structure'].lower()} shows "
            f"${t['ev_fill']:,.0f} EV per ${t['max_loss']:,.0f} at risk at your fill.")


def rerank(tickers: list[dict], s, now=None) -> dict:
    """Re-apply the gates to snapshot results with new thresholds: tier and price labels are recomputed from the
    stored ATM spread, open interest and ratios. Structures and EVs stay as scanned (changing strikes needs a scan)."""
    out = []
    for c in tickers:
        c = dict(c)
        atm = c.get("atm1") or {}
        if atm:
            c["tier"] = liquidity_tier(atm.get("spread_pct"), atm.get("oi"), s)
        if not _bad(c.get("ratio")):
            c["ratio_label"] = price_label(c["ratio"], s)
        if not _bad(c.get("ratio_sameq")):
            c["ratio_sameq_label"] = price_label(c["ratio_sameq"], s)
            c["ratios_disagree"] = c["ratio_label"] != c["ratio_sameq_label"]
        out.append(c)
    return rank(out, s, now)

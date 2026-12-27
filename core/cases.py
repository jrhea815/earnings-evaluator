"""Rule-based bull and bear cases for a ticker. Each line quotes the number that triggered it; no generated prose."""
from __future__ import annotations

import math


def _ok(v) -> bool:
    return v is not None and not (isinstance(v, float) and (math.isnan(v) or math.isinf(v)))


def cases(res: dict, fund: dict | None = None, peers: dict | None = None) -> dict:
    bull, bear = [], []
    eps = [e for e in res.get("eps_history") or [] if _ok(e.get("surprise_pct"))]
    if eps:
        streak = 0
        for e in reversed(eps):
            if e["surprise_pct"] > 0:
                streak += 1
            else:
                break
        last4 = eps[-4:]
        misses = sum(e["surprise_pct"] < 0 for e in last4)
        avg = sum(e["surprise_pct"] for e in last4) / len(last4)
        if streak >= 3:
            bull.append(f"Beat EPS estimates {streak} reports in a row; average surprise over the last "
                        f"{len(last4)} was {avg:+.1f}%.")
        if misses >= 2:
            bear.append(f"Missed EPS estimates in {misses} of the last {len(last4)} reports.")
    s = res.get("summary") or {}
    n_sq = s.get("sameq_n") or 0
    if n_sq >= 4:
        up, down = s.get("sameq_up", 0), s.get("sameq_down", 0)
        if up >= 0.7 * n_sq:
            bull.append(f"Rose after {up} of {n_sq} same-quarter reports.")
        if down >= 0.7 * n_sq:
            bear.append(f"Fell after {down} of {n_sq} same-quarter reports.")
    ru = res.get("runup") or {}
    rel = ru.get("vs_spy20")
    if _ok(rel):
        if rel <= -5:
            bull.append(f"Lagged SPY by {abs(rel):.1f} points over 20 sessions, so expectations may be low going in.")
        elif rel >= 5:
            bear.append(f"Beat SPY by {rel:.1f} points over 20 sessions; some good news may be priced in.")
    m = res.get("model") or {}
    pu = m.get("p_up")
    if m.get("status") == "ok" and _ok(pu):
        if pu >= 0.58:
            bull.append(f"Past reactions lean up: the move model puts P(up) at {pu:.0%} from {m.get('n')} reports.")
        elif pu <= 0.42:
            bear.append(f"Past reactions lean down: the move model puts P(up) at {pu:.0%} from {m.get('n')} reports.")
    if peers and peers.get("status") == "ok" and _ok(peers.get("pe_vs_median_pct")):
        d, pe, med = peers["pe_vs_median_pct"], peers["pe"], peers["sector_median_pe"]
        if d <= -20:
            bull.append(f"P/E {pe:.1f} is {abs(d):.0f}% below the {peers['sector']} median of {med:.1f}.")
        elif d >= 20:
            bear.append(f"P/E {pe:.1f} is {d:.0f}% above the {peers['sector']} median of {med:.1f}.")
    if fund:
        est = {r["period"]: r for r in fund.get("eps_estimates") or []}
        g = (est.get("0q") or {}).get("growth")
        if _ok(g):
            if g >= 0.10:
                bull.append(f"Analysts expect quarterly EPS {g:+.0%} versus a year ago "
                            f"({int(est['0q'].get('numberOfAnalysts') or 0)} estimates).")
            elif g < 0:
                bear.append(f"Analysts expect quarterly EPS {g:+.0%} versus a year ago.")
    return {"bull": bull, "bear": bear,
            "note": "Each line is a fixed rule applied to the numbers on this page. It is not a forecast."}

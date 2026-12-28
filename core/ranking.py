"""Pick the cards: best structure per ticker (already chosen in the pipeline), "Thin edge" below every card without
it, then EV / max loss. Count how many names each rule removed."""
from __future__ import annotations

from core.pipeline import RULES


def sort_key(card: dict):
    return (bool(card.get("thin_edge")), -(card.get("ev_per_risk") or 0.0))


def rank(results: list[dict], cfg) -> dict:
    cards = sorted((r["card"] for r in results if r.get("card")), key=sort_key)
    skipped = sorted(({"ticker": r["ticker"], "rule": r["skip"]["rule"], "why": r["skip"]["why"]}
                      for r in results if r.get("skip")), key=lambda s: (RULES.index(s["rule"]), s["ticker"]))
    removed = {rule: 0 for rule in RULES}
    for s in skipped:
        removed[s["rule"]] += 1
    left, funnel = len(results), []
    for rule in RULES:
        left -= removed[rule]
        funnel.append({"rule": rule, "removed": removed[rule], "left": left})
    return {"cards": cards[: cfg.max_cards], "n_passed": len(cards), "skipped": skipped, "funnel": funnel,
            "n_scanned": len(results)}

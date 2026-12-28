"""Pick the cards: best structure per ticker (already chosen in the pipeline), and separately the best per ticker
within each trade size, "Thin edge" below every card without
it, then EV / max loss. Count how many names each rule removed."""
from __future__ import annotations

from config import SIZE_BUCKETS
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
    every = [c for r in results for c in (r.get("cards") or ([r["card"]] if r.get("card") else []))]
    by_size = {k: sorted((c for c in every if c.get("size") == k), key=sort_key)[: cfg.max_cards]
               for k, *_ in SIZE_BUCKETS}
    return {"cards": cards[: cfg.max_cards], "by_size": by_size, "n_passed": len(cards), "skipped": skipped,
            "funnel": funnel, "n_scanned": len(results)}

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
    pool = sorted((c for r in results for c in (r.get("cards") or ([r["card"]] if r.get("card") else []))),
                  key=sort_key)
    by_size = {k: select(pool, cfg, size=k) for k, *_ in SIZE_BUCKETS}
    return {"cards": cards[: cfg.max_cards], "by_size": by_size, "pool": pool, "n_passed": len(cards),
            "skipped": skipped, "funnel": funnel, "n_scanned": len(results)}


def select(pool: list[dict], cfg, size: str | None = None, types=None, limit="cfg") -> list[dict]:
    """The page's view: cards of one size (None = any) and the chosen trade types (None = all), then the best per
    ticker, best first, at most max_cards. Filters only narrow the list; they never loosen a rule."""
    from config import size_bucket
    seen, out = set(), []
    for c in sorted(pool, key=sort_key):
        if size and (c.get("size") or (size_bucket(c["max_loss"]) if "max_loss" in c else None)) != size:
            continue
        if types is not None and c["structure"] not in types:
            continue
        if c["ticker"] in seen:
            continue
        seen.add(c["ticker"])
        out.append(c)
    return out[: cfg.max_cards] if limit == "cfg" else out[:limit] if limit else out

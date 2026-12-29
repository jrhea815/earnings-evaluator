"""In play: once a card's enter-by time passes, it is frozen exactly as the last scan before that time showed it,
and kept until its last possible exit. Never recalculated or dropped early: you may be holding that trade."""
from __future__ import annotations

import pandas as pd


def _t(x) -> pd.Timestamp:
    return pd.Timestamp(x)


def key(card: dict) -> tuple:
    """One trade: ticker, report and the exact legs (a ticker can show different structures in different sizes)."""
    legs = tuple((l.get("kind"), l.get("strike"), l.get("qty")) for l in card.get("legs") or [])
    return (card["ticker"], (card.get("report") or {}).get("date"), card.get("expiry"), legs)


def all_cards(snapshot: dict) -> list[dict]:
    """Every trade card a snapshot showed, in any size view, without repeats."""
    out, seen = [], set()
    for c in (list(snapshot.get("cards") or []) + list(snapshot.get("pool") or [])
              + [c for v in (snapshot.get("by_size") or {}).values() for c in v]):
        if key(c) not in seen:
            out.append(c)
            seen.add(key(c))
    return out


def carry(prev: dict | None, now) -> list[dict]:
    """Cards to show under In play after a scan at `now`, from the previous snapshot:
    its In play cards that are still before their last exit, plus its trade cards whose enter-by has passed."""
    if not prev:
        return []
    now = _t(now)
    out, seen = [], set()
    for c in list(prev.get("in_play") or []) + all_cards(prev):
        last = _t(c["plan"]["last_exit"])
        if _t(c["enter_by"]) <= now < last and key(c) not in seen:
            frozen = dict(c)
            frozen.setdefault("frozen_at", prev.get("meta", {}).get("created"))
            out.append(frozen)
            seen.add(key(c))
    return out


def split(snapshot: dict, now, size: str | None = None, types=None, cfg=None) -> tuple[list[dict], list[dict]]:
    """For the page between scans: (trade cards still enterable, in-play cards), both filtered by `size` and
    `types` (None = any) and narrowed to the best card per ticker, as the page shows them. A card whose enter-by
    passed since the scan moves to In play; in-play cards past their last exit drop off."""
    from config import CONFIG, size_bucket
    from core.ranking import select
    cfg = cfg or CONFIG
    now = _t(now)
    if "pool" in snapshot:
        cands = list(snapshot["pool"])
    else:                                            # older snapshots: the overall and per-size lists
        cands = all_cards(snapshot)
        if size is None:
            cands = list(snapshot.get("cards") or [])
    live = select([c for c in cands if now < _t(c["enter_by"])], cfg, size, types)
    play = [c for c in (snapshot.get("in_play") or []) + all_cards(snapshot)
            if _t(c["enter_by"]) <= now < _t(c["plan"]["last_exit"])]
    seen, uniq = set(), []
    for c in play:
        if key(c) not in seen:
            uniq.append(c)
            seen.add(key(c))
    return live, select(uniq, cfg, size, types, limit=None)

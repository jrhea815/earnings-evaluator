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
    for c in list(snapshot.get("cards") or []) + [c for v in (snapshot.get("by_size") or {}).values() for c in v]:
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


def split(snapshot: dict, now, size: str | None = None) -> tuple[list[dict], list[dict]]:
    """For the page between scans: (trade cards still enterable, in-play cards). `size` picks one trade-size list
    (None = the overall best). A trade card from any list whose enter-by passed since the scan moves to In play,
    whatever size is shown; in-play cards past their last exit drop off."""
    now = _t(now)
    if size is None:
        shown = snapshot.get("cards") or []
    elif "by_size" in snapshot:
        shown = snapshot["by_size"].get(size) or []
    else:                                            # older snapshot: only the overall cards, sorted by size
        from config import size_bucket
        shown = [c for c in snapshot.get("cards") or [] if size_bucket(c["max_loss"]) == size]
    live = [c for c in shown if now < _t(c["enter_by"])]
    play = [c for c in all_cards(snapshot) if now >= _t(c["enter_by"])]
    play = [c for c in (snapshot.get("in_play") or []) + play if now < _t(c["plan"]["last_exit"])]
    seen, uniq = set(), []
    for c in play:
        if key(c) not in seen:
            uniq.append(c)
            seen.add(key(c))
    return live, uniq

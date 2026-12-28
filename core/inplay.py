"""In play: once a card's enter-by time passes, it is frozen exactly as the last scan before that time showed it,
and kept until its last possible exit. Never recalculated or dropped early: you may be holding that trade."""
from __future__ import annotations

import pandas as pd


def _t(x) -> pd.Timestamp:
    return pd.Timestamp(x)


def key(card: dict) -> tuple:
    return (card["ticker"], (card.get("report") or {}).get("date"))


def carry(prev: dict | None, now) -> list[dict]:
    """Cards to show under In play after a scan at `now`, from the previous snapshot:
    its In play cards that are still before their last exit, plus its trade cards whose enter-by has passed."""
    if not prev:
        return []
    now = _t(now)
    out, seen = [], set()
    for c in list(prev.get("in_play") or []) + list(prev.get("cards") or []):
        last = _t(c["plan"]["last_exit"])
        if _t(c["enter_by"]) <= now < last and key(c) not in seen:
            frozen = dict(c)
            frozen.setdefault("frozen_at", prev.get("meta", {}).get("created"))
            out.append(frozen)
            seen.add(key(c))
    return out


def split(snapshot: dict, now) -> tuple[list[dict], list[dict]]:
    """For the page between scans: (trade cards still enterable, in-play cards). A trade card whose enter-by passed
    since the scan moves to In play; in-play cards past their last exit drop off."""
    now = _t(now)
    live, play = [], []
    for c in snapshot.get("cards") or []:
        (live if now < _t(c["enter_by"]) else play).append(c)
    play = [c for c in (snapshot.get("in_play") or []) + play if now < _t(c["plan"]["last_exit"])]
    seen, uniq = set(), []
    for c in play:
        if key(c) not in seen:
            uniq.append(c)
            seen.add(key(c))
    return live, uniq

"""Is a scheduled scan due right now? GitHub Actions often starts scheduled runs late (hours, at times), so the
workflow fires every 15 minutes through the trading day and this check decides: scan when today's latest slot
(10:30 AM or 3:00 PM ET) has started, the market is still open, and no scan has finished since that slot. A late
start still catches up before the close; a run after the close never scans (no live quotes). Prints
run=true/false and writes it to $GITHUB_OUTPUT when set."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pandas as pd

from config import CONFIG
from core import trading_calendar as tc

LATEST = Path(__file__).resolve().parent.parent / "data" / "latest.json"
EARLY = pd.Timedelta(minutes=10)   # a scan started up to 10 minutes before a slot counts for it (as on the page)


def current_slot(now, cfg=CONFIG) -> pd.Timestamp | None:
    """Start of today's latest slot that has begun, if today is a trading day and the market hasn't closed yet."""
    now = pd.Timestamp(now).tz_convert(tc.ET)
    day = now.tz_localize(None).normalize()
    if not tc.is_session(day):
        return None
    close = tc.session_close(day)
    if now >= close:
        return None
    started = []
    for s in cfg.scan_times:
        h, m = map(int, s.split(":"))
        start = pd.Timestamp(day).tz_localize(tc.ET) + pd.Timedelta(hours=h, minutes=m)
        if start <= now and start < close:
            started.append(start)
    return max(started) if started else None


def due(now, last_scan=None, cfg=CONFIG) -> str | None:
    """The slot ('10:30') to scan for now, or None: none has started today, the market is closed, or the latest
    snapshot (`last_scan`, its created time) already covers the slot."""
    slot = current_slot(now, cfg)
    if slot is None:
        return None
    if last_scan is not None and pd.Timestamp(last_scan).tz_convert(tc.ET) >= slot - EARLY:
        return None
    return f"{slot:%H:%M}"


def last_scan_time(path: Path = LATEST) -> pd.Timestamp | None:
    try:
        return pd.Timestamp(json.loads(path.read_text(encoding="utf-8"))["created"])
    except Exception:
        return None


def main() -> int:
    force = os.environ.get("FORCE_SCAN", "").lower() == "true"
    now = pd.Timestamp.now(tz=tc.ET)
    slot = due(now, last_scan_time())
    run = force or slot is not None
    if force:
        why = "forced"
    elif slot:
        why = f"the {slot} ET scan" + ("" if now - current_slot(now) < pd.Timedelta(minutes=15)
                                       else f", started late at {now:%I:%M %p} ET")
    else:
        why = "no scheduled scan is due now (none started yet today, market closed, or already scanned)"
    print(f"run={'true' if run else 'false'} ({why})")
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a", encoding="utf-8") as f:
            f.write(f"run={'true' if run else 'false'}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Is the snapshot older than the last scheduled scan? Scheduled scans run on trading days at config.scan_times (ET).
A scan counts as due `scan_minutes` after it starts, so a scan still running doesn't flag the page as stale."""
from __future__ import annotations

import pandas as pd

from core import trading_calendar as tc


def _slot(day, hhmm: str) -> pd.Timestamp:
    h, m = map(int, hhmm.split(":"))
    return pd.Timestamp(tc.to_date(day)).tz_localize(tc.ET) + pd.Timedelta(hours=h, minutes=m)


def last_due(now, cfg) -> pd.Timestamp:
    """Start time of the latest scheduled scan that should have finished by `now`."""
    now = pd.Timestamp(now).tz_convert(tc.ET)
    grace = pd.Timedelta(minutes=cfg.scan_minutes)
    day = tc.session_on_or_before(now.tz_localize(None).normalize())
    for _ in range(10):
        slots = [s for s in (_slot(day, t) for t in cfg.scan_times)
                 if s < tc.session_close(day) and s + grace <= now]
        if slots:
            return max(slots)
        day = tc.previous_session(day)
    raise ValueError("no scheduled scan found")


def status(created, now, cfg) -> dict:
    """{'stale': bool, 'due': last scheduled start}. A snapshot started within 10 minutes before the slot counts."""
    due = last_due(now, cfg)
    created = pd.Timestamp(created)
    return {"stale": created < due - pd.Timedelta(minutes=10), "due": due}

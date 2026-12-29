"""Is a scheduled scan due right now? GitHub Actions schedules run in UTC and can start late, so the workflow fires
at both possible UTC times for each ET slot (summer and winter) and this check keeps only the one inside the slot's
window on a trading day. Prints run=true/false and writes it to $GITHUB_OUTPUT when set."""
from __future__ import annotations

import os
import sys

import pandas as pd

from config import CONFIG
from core import trading_calendar as tc


def due(now, cfg=CONFIG, window_min: int | None = None) -> str | None:
    """The ET slot ('10:30') whose window [slot, slot + window) holds `now` on a trading day, else None."""
    window = pd.Timedelta(minutes=window_min if window_min is not None else cfg.scan_minutes)
    now = pd.Timestamp(now).tz_convert(tc.ET)
    day = now.tz_localize(None).normalize()
    if not tc.is_session(day):
        return None
    for s in cfg.scan_times:
        h, m = map(int, s.split(":"))
        start = pd.Timestamp(day).tz_localize(tc.ET) + pd.Timedelta(hours=h, minutes=m)
        if start <= now < start + window:
            return s
    return None


def main() -> int:
    force = os.environ.get("FORCE_SCAN", "").lower() == "true"
    slot = due(pd.Timestamp.now(tz=tc.ET))
    run = force or slot is not None
    why = "forced" if force else (f"the {slot} ET scan" if slot else "no scheduled scan is due now")
    print(f"run={'true' if run else 'false'} ({why})")
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a", encoding="utf-8") as f:
            f.write(f"run={'true' if run else 'false'}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())

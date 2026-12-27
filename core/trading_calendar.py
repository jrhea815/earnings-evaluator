"""NYSE trading days, earnings reaction sessions and enter-by times (holidays and early closes included)."""
from __future__ import annotations

import datetime as dt
from functools import lru_cache

import exchange_calendars as xc
import pandas as pd

ET = "America/New_York"
BEFORE_OPEN, AFTER_CLOSE, UNKNOWN = "before open", "after close", "unknown"


@lru_cache(maxsize=1)
def nyse():
    return xc.get_calendar("XNYS", start="2005-01-03")


def _day(d) -> pd.Timestamp:
    return pd.Timestamp(d).tz_localize(None).normalize() if pd.Timestamp(d).tzinfo else pd.Timestamp(d).normalize()


def is_session(d) -> bool:
    return bool(nyse().is_session(_day(d)))


def session_on_or_after(d) -> pd.Timestamp:
    return nyse().date_to_session(_day(d), direction="next")


def session_on_or_before(d) -> pd.Timestamp:
    return nyse().date_to_session(_day(d), direction="previous")


def next_session(d) -> pd.Timestamp:
    """First session strictly after d."""
    return session_on_or_after(_day(d) + pd.Timedelta(days=1))


def previous_session(d) -> pd.Timestamp:
    """Last session strictly before d."""
    return session_on_or_before(_day(d) - pd.Timedelta(days=1))


def trading_days(start, n: int) -> list[pd.Timestamp]:
    """The next n sessions starting on or after `start` (holidays skipped)."""
    out, d = [], session_on_or_after(start)
    while len(out) < n:
        out.append(d)
        d = next_session(d)
    return out


def reaction_session(report_date, session: str) -> pd.Timestamp:
    """First session whose close reflects the report.

    before open -> the report day itself if it is a session, else the next session.
    after close -> the next session strictly after the report day.
    Callers must resolve "unknown" first (see earnings.resolve_session).
    """
    if session == BEFORE_OPEN:
        return session_on_or_after(report_date)
    if session == AFTER_CLOSE:
        return next_session(report_date)
    raise ValueError(f"reaction_session needs a known session, got {session!r}")


def base_session(reaction: pd.Timestamp) -> pd.Timestamp:
    """Last session before the news: the session right before the reaction session."""
    return previous_session(reaction)


def session_close(d) -> pd.Timestamp:
    """Close of session d in ET (early closes respected)."""
    return nyse().session_close(_day(d)).tz_convert(ET)


def enter_by(report_date, session: str) -> pd.Timestamp:
    """Latest moment to open a position: the close of the last session before the news.

    A before-open report means the prior session's close; an after-close report means that day's close.
    """
    return session_close(base_session(reaction_session(report_date, session)))


def market_open(now: pd.Timestamp | None = None) -> bool:
    now = pd.Timestamp.now(tz=ET) if now is None else pd.Timestamp(now)
    if now.tzinfo is None:
        now = now.tz_localize(ET)
    try:
        return bool(nyse().is_open_on_minute(now.floor("min")))
    except Exception:   # outside the calendar's range
        return False


def year_fraction(start, end) -> float:
    """Calendar days between two dates divided by 365 (the spec's T)."""
    return (_day(end) - _day(start)).days / 365.0


def today_et() -> pd.Timestamp:
    return pd.Timestamp.now(tz=ET).tz_localize(None).normalize()


def to_date(d) -> dt.date:
    return _day(d).date()

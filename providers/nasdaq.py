"""Nasdaq's public earnings calendar (the reference notebook's source), with Yahoo's calendar as fallback."""
from __future__ import annotations

from curl_cffi import requests as browser_requests

from core.earnings import parse_nasdaq_rows
from providers.base import DataError
from providers.http import retry, throttle

NASDAQ_URL = "https://api.nasdaq.com/api/calendar/earnings"
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                         "Chrome/131.0 Safari/537.36",
           "Accept": "application/json, text/plain, */*", "Accept-Language": "en-US,en;q=0.9",
           "Origin": "https://www.nasdaq.com", "Referer": "https://www.nasdaq.com/"}


def nasdaq_calendar_day(day, timeout: float = 20, session=browser_requests) -> list[dict]:
    """Nasdaq's firewall drops plain Python clients (they time out), so this sends a Chrome-like request."""
    def go():
        throttle("nasdaq", 0.5)
        r = session.get(NASDAQ_URL, params={"date": str(day)}, headers=HEADERS, timeout=timeout,
                        impersonate="chrome")
        r.raise_for_status()
        return r.json()
    try:
        payload = retry(go, attempts=3, base_delay=2.0)
    except Exception as exc:
        raise DataError(f"Nasdaq calendar failed for {day} ({type(exc).__name__})") from exc
    return parse_nasdaq_rows(payload, day)


_nasdaq_down = False


def calendar_day(day, min_market_cap: float = 0) -> tuple[list[dict], str, list[str]]:
    """(rows, source used, problems). Tries Nasdaq, then Yahoo."""
    from providers.yahoo import yahoo_calendar_day
    global _nasdaq_down
    problems = []
    if not _nasdaq_down:
        try:
            rows = nasdaq_calendar_day(day)
            if rows:
                return rows, "Nasdaq", problems
            problems.append(f"Nasdaq returned no rows for {day}")
        except DataError as e:
            _nasdaq_down = True        # don't wait on it again for the rest of this run
            problems.append(str(e))
    try:
        return yahoo_calendar_day(day, min_market_cap), "Yahoo", problems
    except DataError as e:
        problems.append(str(e))
        return [], "none", problems

"""Nasdaq calendar request: Chrome-like client, retries, plain-language failure. No network."""
import pytest

from providers import nasdaq
from providers.base import DataError


class Resp:
    def __init__(self, payload): self.payload = payload
    def raise_for_status(self): pass
    def json(self): return self.payload


class FakeSession:
    def __init__(self, fails, payload=None):
        self.fails, self.payload, self.calls = fails, payload, []

    def get(self, url, **kw):
        self.calls.append(kw)
        if len(self.calls) <= self.fails:
            raise TimeoutError("read timed out")
        return Resp(self.payload)


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr(nasdaq, "throttle", lambda *a: None)
    monkeypatch.setattr("providers.http.time.sleep", lambda s: None)


def test_retries_a_timeout_then_succeeds(monkeypatch):
    monkeypatch.setattr(nasdaq, "parse_nasdaq_rows", lambda payload, day: payload["rows"])
    s = FakeSession(fails=2, payload={"rows": [{"symbol": "AAA"}]})
    assert nasdaq.nasdaq_calendar_day("2027-01-05", session=s) == [{"symbol": "AAA"}]
    assert len(s.calls) == 3
    assert all(c["impersonate"] == "chrome" and c["timeout"] == 20 for c in s.calls)


def test_gives_up_after_three_tries_with_a_clear_error():
    s = FakeSession(fails=99)
    with pytest.raises(DataError, match=r"Nasdaq calendar failed for 2027-01-05 \(TimeoutError\)"):
        nasdaq.nasdaq_calendar_day("2027-01-05", session=s)
    assert len(s.calls) == 3

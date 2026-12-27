"""Social sources (mocked HTTP), scorecard intervals, settings round trip."""
import pandas as pd
import pytest

from core import scorecard
from providers import DataError, social


class Resp:
    def __init__(self, code, payload):
        self.status_code, self._p, self.text = code, payload, str(payload)

    def json(self):
        return self._p


def test_stocktwits_parses_tags(monkeypatch):
    payload = {"messages": [{"body": "calls printing", "created_at": "2026-12-26T15:00:00Z",
                             "entities": {"sentiment": {"basic": "Bullish"}}},
                            {"body": "meh", "created_at": "2026-12-26T16:00:00Z", "entities": {}}]}
    monkeypatch.setattr(social.requests, "get", lambda *a, **k: Resp(200, payload))
    out = social.stocktwits("jpm")
    assert [p["tag"] for p in out] == ["Bullish", ""] and out[0]["when"] == "2026-12-26 15:00"


def test_stocktwits_http_error_is_dataerror(monkeypatch):
    monkeypatch.setattr(social.requests, "get", lambda *a, **k: Resp(403, {}))
    with pytest.raises(DataError, match="403"):
        social.stocktwits("JPM")


def test_reddit_without_keys_says_why():
    with pytest.raises(DataError, match="REDDIT_CLIENT_ID"):
        social.reddit("JPM", None, None)


def test_reddit_oauth_flow_and_ticker_filter(monkeypatch):
    social._token.clear()
    seen = {}

    def post(url, auth, data, headers, timeout):
        seen["post"] = (url, auth, data)
        return Resp(200, {"access_token": "tok", "expires_in": 3600})

    def get(url, timeout, headers, params):
        seen["get"] = (url, headers["Authorization"])
        return Resp(200, {"data": {"children": [
            {"data": {"title": "JPM earnings play", "selftext": "", "subreddit": "options", "created_utc": 0, "score": 5}},
            {"data": {"title": "JPMorgan unrelated? no ticker", "selftext": "", "subreddit": "stocks", "created_utc": 0, "score": 1}}]}})
    monkeypatch.setattr(social.requests, "post", post)
    monkeypatch.setattr(social.requests, "get", get)
    out = social.reddit("JPM", "id", "secret")
    assert seen["post"][2] == {"grant_type": "client_credentials"} and seen["post"][1] == ("id", "secret")
    assert seen["get"][0].startswith("https://oauth.reddit.com/") and seen["get"][1] == "bearer tok"
    assert len(out) == 1 and out[0]["source"] == "r/options"


def test_wilson_interval():
    lo, hi = scorecard.wilson(5, 10)
    assert lo < 0.5 < hi and hi - lo > 0.4          # 10 results: very wide
    lo2, hi2 = scorecard.wilson(50, 100)
    assert hi2 - lo2 < hi - lo


def test_summary_columns():
    df = pd.DataFrame({"status": ["settled"] * 3, "mode": ["IV Crush"] * 3, "result": [10.0, -5.0, 3.0],
                       "ev_fill": [4.0, 4.0, 4.0]})
    s = scorecard.summary(df, "mode")
    assert s.iloc[0]["n"] == 3 and s.iloc[0]["hit_rate"] == pytest.approx(2 / 3)

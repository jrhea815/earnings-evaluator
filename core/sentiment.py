"""Crowd sentiment scoring and the money-vs-mood comparison (chain viewer cells 10-11). Context only:
nothing here feeds the ranking. Fetching lives in providers/; this module only scores."""
from __future__ import annotations

import re

import pandas as pd

SLANG = {"calls": 1.5, "call": 1.0, "moon": 2.5, "mooning": 2.5, "rocket": 2.0, "bullish": 2.5, "long": 0.8,
         "rip": 1.5, "squeeze": 1.5, "beat": 1.5, "beats": 1.5, "upgrade": 2.0, "breakout": 2.0, "buy": 1.2,
         "puts": -1.5, "put": -1.0, "bearish": -2.5, "short": -1.0, "dump": -2.5, "dumping": -2.5, "tank": -2.5,
         "tanking": -2.5, "puke": -2.5, "miss": -1.5, "misses": -1.5, "downgrade": -2.0, "sell": -1.2,
         "overvalued": -1.8, "bagholder": -2.0, "bagholders": -2.0, "crash": -2.8, "drill": -2.0}

try:
    from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer
    _vader = SentimentIntensityAnalyzer()
    _vader.lexicon.update(SLANG)

    def score(text: str) -> float:
        return _vader.polarity_scores(text or "")["compound"]
    SCORER = "VADER + trading slang"
except ImportError:  # pragma: no cover
    def score(text: str) -> float:
        words = re.findall(r"[a-z']+", (text or "").lower())
        hits = [SLANG[w] for w in words if w in SLANG]
        return max(-1.0, min(1.0, sum(hits) / 4)) if hits else 0.0
    SCORER = "trading-slang word list"


def score_posts(posts: list[dict]) -> pd.DataFrame:
    """posts: dicts with source, when, text, tag. A StockTwits Bullish/Bearish self-tag overrides the text score."""
    crowd = pd.DataFrame(posts, columns=["source", "when", "text", "tag"])
    crowd["score"] = crowd["text"].map(score).astype(float)
    bull, bear = crowd["tag"] == "Bullish", crowd["tag"] == "Bearish"
    crowd.loc[bull, "score"] = crowd.loc[bull, "score"].clip(lower=0.5)
    crowd.loc[bear, "score"] = crowd.loc[bear, "score"].clip(upper=-0.5)
    crowd["mood"] = pd.cut(crowd["score"], [-1.01, -0.05, 0.05, 1.01], labels=["bearish", "neutral", "bullish"])
    crowd["group"] = crowd["source"].where(~crowd["source"].astype(str).str.startswith("r/"), "reddit")
    return crowd


def crowd_lean(crowd: pd.DataFrame) -> tuple[str, float]:
    if crowd.empty:
        return "no data", float("nan")
    avg = float(crowd["score"].mean())
    return ("BULLISH" if avg >= 0.15 else "BEARISH" if avg <= -0.15 else "MIXED"), avg


def money_vs_mood(flow: str, crowd: str) -> str:
    if "no data" in (flow, crowd):
        return "One side has no data, so there is nothing to compare."
    if flow == crowd == "MIXED":
        return ("Neither the money nor the talk has a clear lean. No edge from positioning here; "
                "the implied move versus past earnings moves is the better guide.")
    if flow == crowd:
        return (f"The money and the talk agree ({flow.lower()}). A crowded view means much of it may already be "
                "in the price, so check the implied move before paying up for options.")
    if "MIXED" in (flow, crowd):
        clear, who = (flow, "options flow") if flow != "MIXED" else (crowd, "crowd")
        tail = ("Premium is money at risk, so that lean carries some weight." if who == "options flow"
                else "Talk is cheap until the money follows, so treat it as a weak signal.")
        return f"Only the {who} has a clear lean ({clear.lower()}); the other side is split. {tail}"
    return (f"The money says {flow.lower()}, the crowd says {crowd.lower()}. When they split, the premium is the "
            "vote that cost something, so it usually deserves more weight.")

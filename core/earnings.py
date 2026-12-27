"""Earnings calendar parsing, past reaction moves, same-quarter history and report-time inference."""
from __future__ import annotations

from collections import Counter

import numpy as np
import pandas as pd

from core import trading_calendar as tc
from core.trading_calendar import AFTER_CLOSE, BEFORE_OPEN, UNKNOWN

NASDAQ_WHEN = {"time-pre-market": BEFORE_OPEN, "time-after-hours": AFTER_CLOSE}

# how a past report's session was decided
M_REPORTED, M_USUAL, M_VOLUME = "reported time", "usual session", "volume"


# ---------------------------------------------------------------- calendar parsing
def to_number(text) -> float:
    text = str(text or "").replace("$", "").replace(",", "").strip()
    try:
        return float(text)
    except ValueError:
        return float("nan")


def parse_nasdaq_rows(payload: dict, day) -> list[dict]:
    """Rows of Nasdaq's /api/calendar/earnings response for one day."""
    rows = ((payload or {}).get("data") or {}).get("rows") or []
    out = []
    for x in rows:
        tkr = str(x.get("symbol", "")).strip().upper().replace("/", "-")
        if not tkr or not pd.Series([tkr]).str.fullmatch(r"[A-Z][A-Z\-]{0,5}").iloc[0]:
            continue
        out.append({"ticker": tkr, "company": x.get("name", ""), "report_date": tc.to_date(day),
                    "when": NASDAQ_WHEN.get(x.get("time", ""), UNKNOWN),
                    "market_cap": to_number(x.get("marketCap")),
                    "fiscal_quarter": x.get("fiscalQuarterEnding", ""),
                    "eps_forecast": to_number(x.get("epsForecast"))})
    return out


# ---------------------------------------------------------------- sessions
def report_session(ts) -> str | None:
    """'before open' / 'after close' from a past report's ET time; None when unknown or midday."""
    ts = pd.Timestamp(ts)
    h = ts.hour + ts.minute / 60
    if h == 0:
        return None
    if h < 9.5:
        return BEFORE_OPEN
    if h >= 16:
        return AFTER_CLOSE
    return None


def usual_session(sessions) -> str | None:
    """The session a ticker most often reports in, from its known reports. None on a tie or no data."""
    known = Counter(s for s in sessions if s in (BEFORE_OPEN, AFTER_CLOSE))
    if not known:
        return None
    (top, n_top), *rest = known.most_common()
    return None if rest and rest[0][1] == n_top else top


def volume_ratio(prices: pd.DataFrame, day: pd.Timestamp, lookback: int = 20) -> float:
    """Volume on `day` divided by the average of the `lookback` sessions before it."""
    if day not in prices.index or "Volume" not in prices:
        return float("nan")
    i = prices.index.get_loc(day)
    prior = prices["Volume"].iloc[max(0, i - lookback):i]
    avg = prior.mean() if len(prior) else float("nan")
    return float(prices["Volume"].iloc[i] / avg) if avg and avg > 0 else float("nan")


def resolve_session(ts, usual: str | None, prices: pd.DataFrame) -> tuple[str | None, str | None]:
    """(session, method) for a past report. Never takes the bigger of the two moves."""
    s = report_session(ts)
    if s:
        return s, M_REPORTED
    if usual:
        return usual, M_USUAL
    day = pd.Timestamp(ts).normalize()
    bo = volume_ratio(prices, tc.reaction_session(day, BEFORE_OPEN))
    ac = volume_ratio(prices, tc.reaction_session(day, AFTER_CLOSE))
    if np.isnan(bo) and np.isnan(ac):
        return None, None
    if np.isnan(ac) or (not np.isnan(bo) and bo >= ac):
        return BEFORE_OPEN, M_VOLUME
    return AFTER_CLOSE, M_VOLUME


# ---------------------------------------------------------------- reaction measures
def reaction_measures(prices: pd.DataFrame, reaction: pd.Timestamp) -> dict | None:
    """Reaction, opening gap and 5/20-session drift, all in %, for one reaction session.

    Reaction = last close before the news -> close of the reaction session.
    Drift is measured from the reaction close.
    """
    idx = prices.index
    if reaction not in idx:
        return None
    i = idx.get_loc(reaction)
    if i == 0:
        return None
    base_close = prices["Close"].iloc[i - 1]
    if (reaction - idx[i - 1]).days > 6:          # missing data around the report
        return None
    c = prices["Close"].iloc[i]
    out = {"base_date": idx[i - 1], "reaction_date": reaction,
           "move": (c / base_close - 1) * 100,
           "gap": (prices["Open"].iloc[i] / base_close - 1) * 100 if "Open" in prices else float("nan")}
    for n in (5, 20):
        out[f"drift{n}"] = (prices["Close"].iloc[i + n] / c - 1) * 100 if i + n < len(idx) else float("nan")
    return out


def same_quarter(past_day, report_day, window_days: int = 45) -> bool:
    """True when past_day falls near the same calendar date in an earlier year."""
    gap = (pd.Timestamp(report_day) - pd.Timestamp(past_day)).days
    if gap < 300:
        return False
    r = gap % 365.25
    return min(r, 365.25 - r) <= window_days


def normalize_prices(px: pd.DataFrame) -> pd.DataFrame:
    """Daily OHLCV with a naive, normalized date index."""
    px = px.copy()
    idx = pd.DatetimeIndex(px.index)
    if idx.tz is not None:
        idx = idx.tz_convert(tc.ET).tz_localize(None)
    px.index = idx.normalize()
    return px[~px.index.duplicated(keep="last")].sort_index()


def build_history(report_times, prices: pd.DataFrame, report_day, lookback_years: int = 8,
                  window_days: int = 45, as_of=None) -> pd.DataFrame:
    """One row per usable past report before `report_day`.

    report_times: ET timestamps of past reports (time of day kept where known).
    prices: daily OHLCV (see normalize_prices).
    """
    report_day = pd.Timestamp(report_day).normalize()
    as_of = pd.Timestamp(as_of).normalize() if as_of is not None else report_day
    cutoff = as_of - pd.DateOffset(years=lookback_years)
    past = sorted({pd.Timestamp(t) for t in report_times
                   if cutoff <= pd.Timestamp(t) and pd.Timestamp(t).normalize() < report_day})
    cols = ["date", "session", "method", "base_date", "reaction_date", "move", "gap", "drift5", "drift20", "same_quarter"]
    if not past:
        return pd.DataFrame(columns=cols)
    usual = usual_session(report_session(t) for t in past)
    rows = []
    for t in past:
        session, method = resolve_session(t, usual, prices)
        if session is None:
            continue
        try:
            react = tc.reaction_session(t.normalize(), session)
        except Exception:
            continue
        m = reaction_measures(prices, react)
        if m is None:
            continue
        rows.append({"date": t.normalize(), "session": session, "method": method, **m,
                     "same_quarter": same_quarter(t.normalize(), report_day, window_days)})
    return pd.DataFrame(rows, columns=cols)


def method_counts(history: pd.DataFrame) -> dict:
    return {m: int((history["method"] == m).sum()) for m in (M_REPORTED, M_USUAL, M_VOLUME)} if len(history) else {}


def summarize(history: pd.DataFrame, big_move_pct: float = 8.0) -> dict:
    """Headline numbers the notebook showed, from a build_history frame."""
    allm = history["move"].to_numpy(float) if len(history) else np.array([])
    sq = history.loc[history["same_quarter"], "move"].to_numpy(float) if len(history) else np.array([])
    up, down = int((sq > 0).sum()), int((sq < 0).sum())
    hits = int((np.abs(sq) >= big_move_pct).sum())
    return {
        "n_moves": len(allm),
        "all_avg_abs": float(np.abs(allm).mean()) if len(allm) else float("nan"),
        "last_move": float(allm[-1]) if len(allm) else float("nan"),
        "sameq_n": len(sq),
        "sameq_avg_abs": float(np.abs(sq).mean()) if len(sq) else float("nan"),
        "sameq_hits": hits,
        "sameq_up": up,
        "sameq_down": down,
        "lean": "up" if up >= down + 2 else "down" if down >= up + 2 else "-",
        "methods": method_counts(history),
    }


def realized_vol(prices: pd.DataFrame, exclude_dates=(), window: int = 60, as_of=None) -> float:
    """Annualized close-to-close vol over the last `window` sessions, skipping earnings reaction days."""
    closes = prices["Close"]
    if as_of is not None:
        closes = closes[closes.index <= pd.Timestamp(as_of)]
    rets = np.log(closes / closes.shift(1)).dropna()
    rets = rets[~rets.index.isin(pd.DatetimeIndex(list(exclude_dates)))]
    rets = rets.iloc[-window:]
    if len(rets) < 20:
        return float("nan")
    return float(rets.std(ddof=1) * np.sqrt(252))


# ---------------------------------------------------------------- the upcoming report
def reconcile_report(nasdaq_date, nasdaq_when: str, yahoo_date=None, usual: str | None = None) -> dict:
    """Decide the upcoming report's date and session, and flag doubts.

    The session used for the expiry is the latest plausible one (so the expiry covers the reaction);
    the session used for the enter-by time is the earliest plausible one (so you are never told too late).
    """
    flags = []
    date = pd.Timestamp(nasdaq_date).normalize()
    if yahoo_date is not None and not pd.isna(yahoo_date):
        y = pd.Timestamp(yahoo_date).normalize()
        if y != date:
            flags.append(f"sources disagree on the date (Nasdaq {date:%m/%d}, Yahoo {y:%m/%d})")
    session = nasdaq_when if nasdaq_when in (BEFORE_OPEN, AFTER_CLOSE) else UNKNOWN
    assumed = session
    if session == UNKNOWN:
        if usual:
            assumed = usual
            flags.append(f"time unconfirmed; assumed {usual} (its usual session)")
        else:
            flags.append("time unconfirmed and no usual session")
    expiry_session = assumed if assumed != UNKNOWN else AFTER_CLOSE
    entry_session = assumed if assumed != UNKNOWN else BEFORE_OPEN
    reaction = tc.reaction_session(date, expiry_session)
    return {"report_date": date, "session": session, "assumed_session": assumed,
            "reaction_date": reaction, "enter_by": tc.enter_by(date, entry_session),
            "confirmed": not flags, "flags": flags}

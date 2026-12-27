"""Report sessions, holidays and the unknown-time fix."""
import numpy as np
import pandas as pd
import pytest

from core import trading_calendar as tc
from core.earnings import (M_REPORTED, M_USUAL, M_VOLUME, build_history, reconcile_report, report_session,
                           resolve_session, same_quarter, summarize, usual_session, realized_vol)
from core.trading_calendar import AFTER_CLOSE, BEFORE_OPEN, UNKNOWN


def T(s):
    return pd.Timestamp(s)


# ---------------------------------------------------------------- sessions and holidays
def test_before_open_reacts_same_day():
    assert tc.reaction_session("2025-10-28", BEFORE_OPEN) == T("2025-10-28")
    assert tc.base_session(T("2025-10-28")) == T("2025-10-27")


def test_after_close_reacts_next_session():
    assert tc.reaction_session("2025-10-28", AFTER_CLOSE) == T("2025-10-29")


def test_after_close_on_friday_skips_weekend():
    assert tc.reaction_session("2025-10-31", AFTER_CLOSE) == T("2025-11-03")


def test_holiday_reaction_day():
    # after close Thu 2025-07-03 (early close); Fri 07-04 is a holiday -> reacts Mon 07-07
    assert tc.reaction_session("2025-07-03", AFTER_CLOSE) == T("2025-07-07")
    # after close Wed before Thanksgiving -> reacts Fri 2025-11-28
    assert tc.reaction_session("2025-11-26", AFTER_CLOSE) == T("2025-11-28")
    # before open on MLK day (closed) -> reacts Tue 2026-01-20, base is Fri 01-16
    assert tc.reaction_session("2026-01-19", BEFORE_OPEN) == T("2026-01-20")
    assert tc.base_session(T("2026-01-20")) == T("2026-01-16")


def test_enter_by_respects_early_close():
    # before open Mon 2025-07-07 -> enter by the close of Thu 07-03, an early (1 PM) close
    eb = tc.enter_by("2025-07-07", BEFORE_OPEN)
    assert eb.date() == T("2025-07-03").date() and eb.hour == 13
    # after close Tue -> that day's 4 PM close
    eb = tc.enter_by("2025-10-28", AFTER_CLOSE)
    assert eb.date() == T("2025-10-28").date() and eb.hour == 16


def test_trading_days_skip_holidays():
    days = tc.trading_days("2025-12-24", 3)
    assert days == [T("2025-12-24"), T("2025-12-26"), T("2025-12-29")]


def test_report_session_from_time():
    assert report_session(T("2024-05-01 07:00")) == BEFORE_OPEN
    assert report_session(T("2024-05-01 16:05")) == AFTER_CLOSE
    assert report_session(T("2024-05-01 00:00")) is None
    assert report_session(T("2024-05-01 12:00")) is None


def test_usual_session():
    assert usual_session([BEFORE_OPEN, AFTER_CLOSE, AFTER_CLOSE, None]) == AFTER_CLOSE
    assert usual_session([BEFORE_OPEN, AFTER_CLOSE]) is None
    assert usual_session([None, None]) is None


# ---------------------------------------------------------------- the unknown-time fix
def _prices(spikes: dict, start="2023-01-03", end="2024-12-31"):
    """Flat test prices on NYSE sessions, with chosen (move %, volume multiple) on given days."""
    days = tc.nyse().sessions_in_range(start, end)
    close = np.full(len(days), 100.0)
    vol = np.full(len(days), 1_000_000.0)
    for d, (move, vmult) in spikes.items():
        i = days.get_loc(T(d))
        close[i:] = close[i:] * (1 + move / 100)
        vol[i] *= vmult
    return pd.DataFrame({"Open": close, "Close": close, "Volume": vol}, index=days)


def test_unknown_time_uses_usual_session_not_bigger_move():
    # Two known after-close reports, then one with no time. The before-open candidate day has the bigger move,
    # but the ticker usually reports after close, so the after-close reaction must be used.
    px = _prices({"2023-05-04": (5, 4), "2023-08-03": (-4, 4),
                  "2024-02-01": (-12, 1.2),     # same-day (before-open candidate): bigger move
                  "2024-02-02": (3, 5)})        # next day (after-close candidate)
    reports = [T("2023-05-03 16:05"), T("2023-08-02 16:10"), T("2024-02-01 00:00")]
    h = build_history(reports, px, "2024-11-01", as_of="2024-11-01")
    row = h[h["date"] == T("2024-02-01")].iloc[0]
    assert row["session"] == AFTER_CLOSE and row["method"] == M_USUAL
    assert row["move"] == pytest.approx(3.0)
    assert summarize(h)["methods"] == {M_REPORTED: 2, M_USUAL: 1, M_VOLUME: 0}


def test_unknown_time_without_usual_uses_volume():
    px = _prices({"2024-02-01": (-12, 1.1), "2024-02-02": (3, 6)})
    session, method = resolve_session(T("2024-02-01"), None, px)
    assert (session, method) == (AFTER_CLOSE, M_VOLUME)
    px = _prices({"2024-02-01": (2, 6), "2024-02-02": (9, 1.1)})
    assert resolve_session(T("2024-02-01"), None, px) == (BEFORE_OPEN, M_VOLUME)


def test_gap_and_drift():
    days = tc.nyse().sessions_in_range("2024-01-02", "2024-03-29")
    close = pd.Series(100.0, index=days)
    i = days.get_loc(T("2024-02-02"))
    close.iloc[i:] = 110.0
    close.iloc[i + 5:] = 121.0
    opn = close.copy()
    opn.iloc[i] = 105.0
    px = pd.DataFrame({"Open": opn, "Close": close, "Volume": 1e6})
    h = build_history([T("2024-02-01 16:30")], px, "2024-12-01", as_of="2024-12-01")
    r = h.iloc[0]
    assert r["move"] == pytest.approx(10) and r["gap"] == pytest.approx(5)
    assert r["drift5"] == pytest.approx(10) and r["drift20"] == pytest.approx(10)


def test_same_quarter_window():
    assert same_quarter(T("2023-11-10"), T("2025-11-18"))
    assert not same_quarter(T("2025-08-10"), T("2025-11-18"))
    assert not same_quarter(T("2025-05-01"), T("2025-11-18"))


def test_realized_vol_excludes_reactions():
    days = tc.nyse().sessions_in_range("2024-01-02", "2024-06-28")
    rng = np.random.default_rng(1)
    close = 100 * np.exp(np.cumsum(rng.normal(0, 0.01, len(days))))
    close[60:] *= 1.30                       # one huge earnings jump
    px = pd.DataFrame({"Close": close}, index=days)
    with_jump = realized_vol(px, [], window=120)
    without = realized_vol(px, [days[60]], window=120)
    assert without < with_jump
    assert without == pytest.approx(0.01 * np.sqrt(252), rel=0.25)


def test_reconcile_flags():
    r = reconcile_report("2026-11-18", UNKNOWN, yahoo_date="2026-11-19", usual=None)
    assert not r["confirmed"] and len(r["flags"]) == 2
    # unknown time, no usual: expiry assumes after close, enter-by assumes before open (earliest)
    assert r["reaction_date"] == T("2026-11-19")
    assert r["enter_by"].date() == T("2026-11-17").date()
    r = reconcile_report("2026-11-18", BEFORE_OPEN, yahoo_date="2026-11-18")
    assert r["confirmed"] and r["reaction_date"] == T("2026-11-18")

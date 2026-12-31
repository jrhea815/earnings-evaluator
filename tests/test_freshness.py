import pandas as pd

from config import Config
from core import freshness
from core import trading_calendar as tc

CFG = Config()
T = lambda s: pd.Timestamp(s, tz=tc.ET)


def test_last_due():
    assert freshness.last_due(T("2027-01-13 11:15"), CFG) == T("2027-01-12 15:00")   # 10:30 scan may still be starting
    assert freshness.last_due(T("2027-01-13 11:31"), CFG) == T("2027-01-13 10:30")
    assert freshness.last_due(T("2027-01-13 16:00"), CFG) == T("2027-01-13 15:00")
    assert freshness.last_due(T("2027-01-17 12:00"), CFG) == T("2027-01-15 15:00")   # Sunday -> Friday
    assert freshness.last_due(T("2027-01-19 09:00"), CFG) == T("2027-01-15 15:00")   # MLK Monday skipped
    # half day: the 3:00 PM slot is after the 1:00 PM close, so only 10:30 counts
    assert freshness.last_due(T("2026-11-27 16:00"), CFG) == T("2026-11-27 10:30")


def test_status():
    assert not freshness.status(T("2027-01-13 10:30"), T("2027-01-13 12:00"), CFG)["stale"]
    assert freshness.status(T("2027-01-12 15:00"), T("2027-01-13 12:00"), CFG)["stale"]
    assert not freshness.status(T("2027-01-15 15:01"), T("2027-01-17 12:00"), CFG)["stale"]


def test_scheduled_slot_check_for_github_actions():
    from scanner.slot import due
    assert due(T("2027-01-13 10:31")) == "10:30"
    assert due(T("2027-01-13 09:30")) is None                         # before the first slot
    assert due(T("2027-01-13 13:40")) == "10:30"                      # GitHub started it 3 hours late: catch up
    assert due(T("2027-07-14 15:20")) == "15:00"
    assert due(T("2027-01-13 16:05")) is None                         # after the close: no live quotes
    assert due(T("2026-11-27 14:00")) is None                         # half day, closed at 1:00 PM
    assert due(T("2026-11-27 12:30")) == "10:30"
    assert due(T("2027-01-18 10:35")) is None                         # MLK Day
    assert due(T("2027-01-16 10:35")) is None                         # Saturday


def test_slot_skips_when_already_scanned():
    from scanner.slot import due
    assert due(T("2027-01-13 11:00"), last_scan=T("2027-01-13 10:34")) is None
    assert due(T("2027-01-13 11:00"), last_scan=T("2027-01-13 10:22")) is None   # started just before the slot
    assert due(T("2027-01-13 11:00"), last_scan=T("2027-01-13 03:00")) == "10:30"  # overnight Refresh doesn't count
    assert due(T("2027-01-13 15:10"), last_scan=T("2027-01-13 10:34")) == "15:00"
    assert due(T("2027-01-13 15:10"), last_scan=T("2027-01-12 15:05")) == "15:00"


def test_last_scan_time_reads_the_pointer(tmp_path):
    from scanner.slot import last_scan_time
    f = tmp_path / "latest.json"
    assert last_scan_time(f) is None
    f.write_text('{"file": "snapshots/x.json.gz", "created": "2027-01-13T10:34:00-05:00"}')
    assert last_scan_time(f) == T("2027-01-13 10:34")

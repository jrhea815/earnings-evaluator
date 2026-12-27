"""Snapshot loading, settings in the session, and the optional live refresh of one ticker. Display layer only."""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import streamlit as st

from core import snapshot as snap_mod
from core import trading_calendar as tc
from core.settings import Settings

DATA_DIR = snap_mod.DATA_DIR


def _mtime(p: Path) -> float:
    try:
        return p.stat().st_mtime
    except OSError:
        return 0.0


@st.cache_data(show_spinner=False)
def _load(data_dir: str, stamp: float):
    return snap_mod.latest(Path(data_dir))


def data_dir() -> Path:
    return Path(st.session_state.get("_data_dir", DATA_DIR))


def load_snapshot(data_dir: Path | None = None) -> tuple[dict | None, str]:
    """(snapshot or None, message). Never raises; never scans."""
    d = Path(data_dir) if data_dir else Path(st.session_state.get("_data_dir", DATA_DIR))
    return _load(str(d), _mtime(d / "latest.json"))


def settings() -> Settings:
    """Session settings: data/settings.json overrides on top of defaults, then anything changed in the app."""
    if "settings" not in st.session_state:
        base = Settings()
        p = Path(st.session_state.get("_data_dir", DATA_DIR)) / "settings.json"
        if p.exists():
            try:
                base = Settings.from_dict({**base.to_dict(), **json.loads(p.read_text(encoding="utf-8"))})
            except Exception:
                pass
        st.session_state["settings"] = base.to_dict()
    return Settings.from_dict(st.session_state["settings"])


def update_settings(**kw) -> None:
    cur = settings().to_dict()
    cur.update(kw)
    st.session_state["settings"] = cur


def age_text(created: str | None) -> str:
    if not created:
        return "unknown age"
    then = pd.Timestamp(created)
    if then.tzinfo is None:
        then = then.tz_localize(tc.ET)
    mins = (pd.Timestamp.now(tz=tc.ET) - then).total_seconds() / 60
    if mins < 90:
        return f"{mins:.0f} min old"
    if mins < 48 * 60:
        return f"{mins / 60:.0f} h old"
    return f"{mins / 1440:.0f} days old"


def fmt_time(ts: str | None) -> str:
    if not ts:
        return "–"
    t = pd.Timestamp(ts)
    if t.tzinfo is None:
        t = t.tz_localize(tc.ET)
    return t.tz_convert(tc.ET).strftime("%a %b %d, %I:%M %p ET").replace(" 0", " ")


def ticker_result(snap: dict | None, ticker: str) -> dict | None:
    live = st.session_state.get("live", {}).get(ticker)
    if live:
        return live["res"]
    return (snap or {}).get("tickers", {}).get(ticker)


def is_live(ticker: str) -> dict | None:
    return st.session_state.get("live", {}).get(ticker)


def _secrets() -> dict:
    try:
        return dict(st.secrets)
    except Exception:
        return {}


def refresh_ticker(ticker: str, snap: dict | None) -> tuple[bool, str]:
    """Live re-analysis of one ticker. Kept in this browser session only; never written to data/."""
    from core import direction
    from core.analyze import analyze_ticker
    from providers import DataError, get_provider
    try:
        provider = get_provider(_secrets())
        row = next((r for r in (snap or {}).get("calendar", []) if r["ticker"] == ticker), None)
        if row is None:
            nxt = provider.next_earnings(ticker)
            if not nxt.get("date"):
                return False, f"No upcoming earnings date found for {ticker}."
            row = {"ticker": ticker, "company": "", "report_date": nxt["date"].date(), "when": "unknown",
                   "market_cap": None, "source": "Yahoo (live)"}
        now = pd.Timestamp.now(tz=tc.ET)
        ctx = {"direction_model": direction.load(DATA_DIR / "models")}
        res = analyze_ticker(row, provider, settings(), as_of=tc.today_et(), now=now, context=ctx)
    except DataError as e:
        return False, f"Live request failed ({e}). Showing the snapshot instead."
    except Exception as e:
        return False, f"Live request failed ({type(e).__name__}: {str(e)[:120]}). Showing the snapshot instead."
    if res.get("error") and not res.get("history"):
        return False, f"Live request failed: {res['error']}. Showing the snapshot instead."
    st.session_state.setdefault("live", {})[ticker] = {"res": snap_mod._restore(snap_mod.jsonable(res)), "at": now.isoformat()}
    return True, "Live data loaded."


# ---------------------------------------------------------------- trades you took
def positions_store():
    from core.positions import JsonFileStore
    return JsonFileStore(Path(st.session_state.get("_data_dir", DATA_DIR)) / "positions.json")


def can_write() -> tuple[bool, str]:
    """Writes are allowed when the app runs on your PC. Streamlit Community Cloud mounts repos under /mount/src and
    its files do not persist, so the hosted app is read-only for trades."""
    root = Path(__file__).resolve().parents[1]
    if str(root).replace("\\", "/").startswith("/mount/src"):
        return False, ("The hosted app can't save trades (its files reset). Take trades from the app on your PC; "
                       "scan.bat pushes them here.")
    d = Path(st.session_state.get("_data_dir", DATA_DIR))
    try:
        d.mkdir(parents=True, exist_ok=True)
        probe = d / ".write_test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
    except OSError:
        return False, "The data folder is not writable here."
    return True, ""


def open_tickers() -> set[str]:
    from core.positions import OPEN
    return {p["ticker"] for p in positions_store().load() if p.get("status") == OPEN}

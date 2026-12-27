"""Live, user-triggered requests (cached a few minutes). Nothing here runs on page load by itself."""
from __future__ import annotations

import pandas as pd
import streamlit as st

from providers import DataError, get_provider
from ui.data import _secrets


def _provider():
    return get_provider(_secrets())


@st.cache_data(ttl=300, show_spinner=False)
def expirations(ticker: str) -> tuple[list[str], str | None]:
    try:
        return list(_provider().expirations(ticker)), None
    except DataError as e:
        return [], str(e)
    except Exception as e:
        return [], f"{type(e).__name__}: {str(e)[:120]}"


@st.cache_data(ttl=300, show_spinner=False)
def chain(ticker: str, expiry: str):
    """(calls, puts, spot, error)."""
    try:
        p = _provider()
        c, pu = p.chain(ticker, expiry)
        return c, pu, float(p.spot(ticker)), None
    except DataError as e:
        return None, None, None, str(e)
    except Exception as e:
        return None, None, None, f"{type(e).__name__}: {str(e)[:120]}"


@st.cache_data(ttl=900, show_spinner=False)
def posts(ticker: str) -> dict:
    """{source: (posts, error)} for StockTwits, Reddit and news. Each source fails independently."""
    from providers import social
    sec = _secrets()
    out = {}
    for name, fn in (("StockTwits", lambda: social.stocktwits(ticker)),
                     ("Reddit", lambda: social.reddit(ticker, sec.get("REDDIT_CLIENT_ID"), sec.get("REDDIT_CLIENT_SECRET"))),
                     ("News", lambda: _provider().news(ticker))):
        try:
            out[name] = (fn(), None)
        except DataError as e:
            out[name] = ([], str(e))
        except Exception as e:
            out[name] = ([], f"{type(e).__name__}: {str(e)[:120]}")
    return out


def stamp() -> str:
    from core import trading_calendar as tc
    return pd.Timestamp.now(tz=tc.ET).strftime("%I:%M %p ET").lstrip("0")

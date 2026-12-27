"""Shared fixtures. Every test runs with network access blocked."""
import math
import socket
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """Block every outbound connection. Loopback stays open: Windows asyncio needs it for its internal self-pipe."""
    real_connect = socket.socket.connect

    def is_loopback(addr) -> bool:
        host = addr[0] if isinstance(addr, tuple) and addr else addr
        return host in ("127.0.0.1", "::1", "localhost")

    def guard_connect(self, addr, *a, **k):
        if is_loopback(addr):
            return real_connect(self, addr, *a, **k)
        raise RuntimeError("network access is blocked in tests")

    def guard(*args, **kwargs):
        raise RuntimeError("network access is blocked in tests")
    monkeypatch.setattr(socket.socket, "connect", guard_connect)
    monkeypatch.setattr(socket, "create_connection", guard)


def synthetic_chain(spot=54.27, T=24 / 365, r=0.04, vol=0.68, strikes=None, half_spread_pct=4.0):
    """A mock chain priced with Black-Scholes at a flat vol. Test-only data."""
    from core.pricing import bs_price
    strikes = strikes if strikes is not None else np.arange(35, 75.01, 2.5)
    out = {}
    for kind in ("C", "P"):
        rows = []
        for k in strikes:
            mid = float(bs_price(spot, k, T, r, vol, kind))
            h = max(mid * half_spread_pct / 100, 0.01)
            rows.append({"strike": float(k), "bid": round(max(mid - h, 0.01), 2), "ask": round(mid + h, 2),
                         "lastPrice": round(mid, 2), "volume": 50, "openInterest": 500})
        out[kind] = pd.DataFrame(rows)
    return out["C"], out["P"]


@pytest.fixture
def chain():
    return synthetic_chain()

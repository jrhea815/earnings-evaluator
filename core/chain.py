"""Options chain tools ported from the chain viewer notebook: tidy, filters, max pain, put/call,
unusual activity, volume by strike and the options-flow lean."""
from __future__ import annotations

import numpy as np
import pandas as pd

SORT_KEYS = {"strike": "strike", "volume": "volume", "oi": "openInterest", "iv": "IV%", "spread": "spread%"}


def tidy(df: pd.DataFrame, price: float | None, T: float | None = None, r: float = 0.04, kind: str | None = None) -> pd.DataFrame:
    """Add mid, spread%, moneyness%, stale and (when T and kind are given) our own Black-Scholes IV%."""
    from core.pricing import implied_vol

    df = df.copy()
    for c in ("bid", "ask", "lastPrice", "volume", "openInterest"):
        if c not in df:
            df[c] = 0.0
        df[c] = pd.to_numeric(df[c], errors="coerce")
    has_quote = (df["bid"] > 0) & (df["ask"] > 0)
    df["stale"] = ~has_quote
    df["mid"] = ((df["bid"] + df["ask"]) / 2).where(has_quote, df["lastPrice"])
    df["spread%"] = ((df["ask"] - df["bid"]) / df["mid"] * 100).where(has_quote & (df["mid"] > 0))
    df["moneyness%"] = (df["strike"] / price - 1) * 100 if price else np.nan
    for c in ("volume", "openInterest"):
        df[c] = df[c].fillna(0).astype(int)
    if T and kind and price:
        df["IV%"] = [implied_vol(m, price, k, T, r, kind) * 100 for m, k in zip(df["mid"], df["strike"])]
    elif "impliedVolatility" in df:
        df["IV%"] = pd.to_numeric(df["impliedVolatility"], errors="coerce") * 100
    else:
        df["IV%"] = np.nan
    if "inTheMoney" not in df and price:
        df["inTheMoney"] = (df["strike"] < price) if kind == "C" else (df["strike"] > price)
    return df


def straddle_move(calls: pd.DataFrame, puts: pd.DataFrame, price: float):
    """(ATM strike, straddle $, straddle as % of price) from tidied frames."""
    common = sorted(set(calls["strike"]) & set(puts["strike"]))
    if not price or not common:
        return None
    k = min(common, key=lambda s: abs(s - price))
    straddle = calls.loc[calls["strike"] == k, "mid"].iloc[0] + puts.loc[puts["strike"] == k, "mid"].iloc[0]
    return k, float(straddle), float(straddle / price * 100)


def max_pain(calls: pd.DataFrame, puts: pd.DataFrame):
    """Strike where option holders' total payout at expiry is smallest."""
    strikes = sorted(set(calls["strike"]) | set(puts["strike"]))

    def payout(s):
        return (((s - calls["strike"]).clip(lower=0) * calls["openInterest"]).sum()
                + ((puts["strike"] - s).clip(lower=0) * puts["openInterest"]).sum())
    return min(strikes, key=payout) if strikes else None


def put_call(calls: pd.DataFrame, puts: pd.DataFrame) -> dict:
    cv, pv = int(calls["volume"].sum()), int(puts["volume"].sum())
    co, po = int(calls["openInterest"].sum()), int(puts["openInterest"].sum())
    return {"call_volume": cv, "put_volume": pv, "pc_volume": pv / cv if cv else float("nan"),
            "call_oi": co, "put_oi": po, "pc_oi": po / co if co else float("nan")}


def filter_chain(df: pd.DataFrame, price, range_pct, min_oi, min_vol, sort_by) -> pd.DataFrame:
    if price and range_pct > 0:
        df = df[df["strike"].between(price * (1 - range_pct / 100), price * (1 + range_pct / 100))]
    df = df[(df["openInterest"] >= min_oi) & (df["volume"] >= min_vol)]
    key = SORT_KEYS.get(sort_by, "strike")
    return df.sort_values(key, ascending=key in ("strike", "spread%"))


def build_flow(chains: list[tuple[str, pd.DataFrame, pd.DataFrame]], price: float) -> pd.DataFrame:
    """Every contract across the scanned expiries with premium, vol/OI, OTM flag and last-trade side.

    chains: (expiry, raw calls, raw puts).
    """
    rows = []
    for exp, calls, puts in chains:
        for kind, df in (("call", calls), ("put", puts)):
            rows.append(tidy(df, price).assign(type=kind, expiry=exp))
    if not rows:
        return pd.DataFrame()
    flow = pd.concat(rows, ignore_index=True)
    flow["vol/OI"] = flow["volume"] / flow["openInterest"].where(flow["openInterest"] > 0)
    flow["premium$"] = flow["volume"] * flow["mid"].fillna(0) * 100
    flow["OTM"] = ((flow["type"] == "call") & (flow["strike"] > price)) | ((flow["type"] == "put") & (flow["strike"] < price))
    flow["money"] = np.where(flow["OTM"], "OTM", "ITM")
    spread = (flow["ask"] - flow["bid"]).where((flow["bid"] > 0) & (flow["ask"] > 0))
    pos = (flow["lastPrice"] - flow["bid"]) / spread              # 0 = at bid, 1 = at ask
    flow["last trade"] = pd.cut(pos, [-np.inf, 0.35, 0.65, np.inf],
                                labels=["near bid", "mid", "near ask"]).astype(str).replace("nan", "-")
    return flow


def unusual(flow: pd.DataFrame, min_volume=100, vol_oi=1.0, min_premium=25_000) -> pd.DataFrame:
    """Contracts where today's volume is new money: vol/OI at or above the flag (or no prior OI) with real premium."""
    if flow.empty:
        return flow
    m = ((flow["volume"] >= min_volume) & ((flow["vol/OI"] >= vol_oi) | (flow["openInterest"] == 0))
         & (flow["premium$"] >= min_premium))
    return flow[m].sort_values("premium$", ascending=False)


def lean(pct: float) -> str:
    if pct != pct:
        return "no data"
    return "BULLISH" if pct >= 60 else "BEARISH" if pct <= 40 else "MIXED"


def flow_lean(flow: pd.DataFrame) -> dict:
    """Which way premium leans. Out-of-the-money premium is the cleanest read (directional bets)."""
    if flow.empty:
        return {"lean": "no data", "call_share": float("nan"), "otm_call_share": float("nan")}

    def prem(mask):
        return float(flow.loc[mask, "premium$"].sum())

    def share(a, b):
        return a / (a + b) * 100 if (a + b) else float("nan")
    call, put = prem(flow["type"] == "call"), prem(flow["type"] == "put")
    oc, op = prem((flow["type"] == "call") & flow["OTM"]), prem((flow["type"] == "put") & flow["OTM"])
    ac = prem((flow["type"] == "call") & (flow["last trade"] == "near ask"))
    ap = prem((flow["type"] == "put") & (flow["last trade"] == "near ask"))
    otm_share = share(oc, op)
    return {"lean": lean(otm_share), "call_premium": call, "put_premium": put, "call_share": share(call, put),
            "otm_call_premium": oc, "otm_put_premium": op, "otm_call_share": otm_share,
            "ask_call_premium": ac, "ask_put_premium": ap}


def volume_by_strike(flow: pd.DataFrame, price: float, range_pct: float = 25) -> pd.DataFrame:
    if flow.empty:
        return pd.DataFrame(columns=["call", "put"])
    win = flow[flow["strike"].between(price * (1 - range_pct / 100), price * (1 + range_pct / 100))]
    by = win.pivot_table(index="strike", columns="type", values="volume", aggfunc="sum", fill_value=0)
    for c in ("call", "put"):
        if c not in by:
            by[c] = 0
    return by[["call", "put"]]

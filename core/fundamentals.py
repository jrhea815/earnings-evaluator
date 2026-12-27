"""Estimates, earnings history and P/E versus sector peers, as plain JSON-friendly dicts."""
from __future__ import annotations

import math
from pathlib import Path

import pandas as pd

PEERS_FILE = Path(__file__).resolve().parents[1] / "data" / "peers.csv"
PEER_COLS = ["ticker", "name", "sector", "industry", "trailing_pe", "forward_pe", "market_cap"]


def _num(v):
    try:
        v = float(v)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(v) or math.isinf(v) else v


def _rows(df, cols) -> list[dict]:
    if df is None or len(df) == 0:
        return []
    out = []
    for idx, r in df.iterrows():
        row = {"period": str(idx.date()) if hasattr(idx, "date") else str(idx)}
        row.update({c: _num(r.get(c)) for c in cols if c in df.columns})
        out.append(row)
    return out


def summarize(f: dict) -> dict:
    """provider.fundamentals(...) -> plain dict for the snapshot."""
    pe = _num(f.get("trailingPE"))
    return {
        "name": f.get("shortName"), "sector": f.get("sector"), "industry": f.get("industry"),
        "trailing_pe": pe if pe and pe > 0 else None, "forward_pe": _num(f.get("forwardPE")),
        "market_cap": _num(f.get("marketCap")),
        "eps_estimates": _rows(f.get("earnings_estimate"), ["avg", "low", "high", "yearAgoEps", "numberOfAnalysts", "growth"]),
        "revenue_estimates": _rows(f.get("revenue_estimate"), ["avg", "low", "high", "yearAgoRevenue", "numberOfAnalysts", "growth"]),
        "eps_history": _rows(f.get("earnings_history"), ["epsActual", "epsEstimate", "epsDifference", "surprisePercent"]),
        "errors": list(f.get("errors") or []),
    }


def load_peers(path: Path | None = None) -> pd.DataFrame:
    p = Path(path) if path else PEERS_FILE
    if not p.exists():
        return pd.DataFrame(columns=PEER_COLS)
    df = pd.read_csv(p)
    for c in ("trailing_pe", "forward_pe", "market_cap"):
        df[c] = pd.to_numeric(df[c], errors="coerce")
    return df


def peer_compare(ticker: str, sector: str | None, pe: float | None, fwd_pe: float | None, market_cap: float | None,
                 peers: pd.DataFrame, n: int = 6) -> dict:
    """P/E against the sector median of the peer table (S&P 500 names), plus the n peers nearest in market cap.

    Negative or missing P/E (losses) is left out of the median.
    """
    if peers is None or peers.empty or not sector:
        return {"status": "no peer table" if peers is None or peers.empty else "sector unknown"}
    sec = peers[(peers["sector"] == sector) & (peers["ticker"] != ticker)]
    valid = sec[sec["trailing_pe"] > 0]
    if len(valid) < 3:
        return {"status": f"fewer than 3 {sector} peers with a P/E"}
    med = float(valid["trailing_pe"].median())
    fmed = float(sec.loc[sec["forward_pe"] > 0, "forward_pe"].median()) if (sec["forward_pe"] > 0).sum() >= 3 else None
    near = sec.copy()
    if market_cap:
        near = near.assign(dist=(near["market_cap"].apply(lambda x: abs(math.log(x / market_cap)) if x and x > 0 else 99)))
        near = near.sort_values("dist")
    near = near.head(n)
    return {
        "status": "ok", "sector": sector, "n_sector": int(len(valid)), "sector_median_pe": med,
        "sector_median_fwd_pe": fmed, "pe": pe, "fwd_pe": fwd_pe,
        "pe_vs_median_pct": (pe / med - 1) * 100 if pe else None,
        "pe_percentile": float((valid["trailing_pe"] < pe).mean() * 100) if pe else None,
        "peers": [{k: (None if isinstance(v, float) and math.isnan(v) else v) for k, v in r.items()}
                  for r in near[["ticker", "name", "trailing_pe", "forward_pe", "market_cap"]].to_dict("records")],
    }

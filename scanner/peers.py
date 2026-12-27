"""Build data/peers.csv (sector, P/E, market cap for the S&P 500 + snapshot tickers) for the P/E-vs-peers view.

    python -m scanner.peers                     # about 5-10 minutes of Yahoo requests
    python -m scanner.peers --if-older-than 7
"""
from __future__ import annotations

import argparse
import sys
import time

import pandas as pd

from core.fundamentals import PEER_COLS, PEERS_FILE
from providers import DataError
from providers.yahoo import YahooData
from scanner.train_direction import UNIVERSE, build_universe


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--if-older-than", type=float)
    a = ap.parse_args(argv)
    if a.if_older_than and PEERS_FILE.exists() and time.time() - PEERS_FILE.stat().st_mtime < a.if_older_than * 86400:
        print("Peer table is recent; skipping.")
        return 0
    log = lambda m: print(m, flush=True)
    tickers = pd.read_csv(UNIVERSE)["ticker"].tolist() if UNIVERSE.exists() else build_universe(log)
    y = YahooData()
    rows, failed = [], 0
    for i, t in enumerate(tickers, 1):
        try:
            info = y._info(t)
        except DataError:
            failed += 1
            continue
        rows.append({"ticker": t, "name": info.get("shortName"), "sector": info.get("sector"),
                     "industry": info.get("industry"), "trailing_pe": info.get("trailingPE"),
                     "forward_pe": info.get("forwardPE"), "market_cap": info.get("marketCap")})
        if i % 100 == 0:
            log(f"  [{i}/{len(tickers)}]")
    df = pd.DataFrame(rows, columns=PEER_COLS)
    for c in ("trailing_pe", "forward_pe", "market_cap"):
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df.to_csv(PEERS_FILE, index=False)
    log(f"Saved {PEERS_FILE.name}: {len(df)} tickers, {df['sector'].nunique()} sectors, {failed} failed")
    return 0


if __name__ == "__main__":
    sys.exit(main())

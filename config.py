"""Every threshold in one place. Plain Python, no Streamlit: core/, scanner/ and the page all read this."""
from __future__ import annotations

from dataclasses import asdict, dataclass, fields

MAX_DAYS_AHEAD = 42

# Trade size = max loss of one contract of the structure, commissions included, in dollars.
# (key, name, low exclusive, high inclusive; None = no limit). The page can show one size at a time.
SIZE_BUCKETS = (
    ("micro", "Micro", 0, 150),
    ("small", "Small", 150, 600),
    ("mid", "Mid", 600, 1500),
    ("large", "Large", 1500, None),
)


def size_bucket(max_loss: float) -> str:
    for key, _, lo, hi in SIZE_BUCKETS:
        if max_loss > lo and (hi is None or max_loss <= hi):
            return key
    return SIZE_BUCKETS[0][0]


def size_label(key: str) -> str:
    """'Small ($150 to $600)'."""
    for k, name, lo, hi in SIZE_BUCKETS:
        if k == key:
            return f"{name} (up to ${hi:,})" if lo == 0 else f"{name} (${lo:,}+)" if hi is None else \
                f"{name} (${lo:,} to ${hi:,})"
    return key                     # about 2 months of trading days: the furthest a scan may look


@dataclass
class Config:
    # ---- scan universe ----
    days_ahead: int = 5                 # trading days of reports per scan (1 to MAX_DAYS_AHEAD)
    min_market_cap: float = 300e6       # skip companies smaller than this ($)
    min_price: float = 3.0              # skip stocks below this ($)
    max_tickers: int = 250              # cap on names per scan, largest market caps first

    # ---- past moves ----
    lookback_years: int = 8
    sameq_window_days: int = 45         # "this quarter" = within this many days of the same date in earlier years
    min_moves: int = 8                  # fewer past moves: skip the ticker

    # ---- pricing ----
    risk_free: float = 0.04
    rv_window: int = 60                 # sessions of realized vol (past reactions excluded) for the fallback base
    crush_floor_var: float = 0.04       # floor on post-crush variance (20% vol)

    # ---- model ----
    criterion: str = "AICc"
    n_sims: int = 20_000
    seed: int = 7
    n_boot: int = 200                   # resamples of the past moves for the EV range

    # ---- which structures to consider ----
    rich_ratio: float = 1.2             # implied / expected above this: iron condors
    cheap_ratio: float = 0.8            # below this: long straddle, long strangle
    up_lean: float = 0.60               # model P(up) at or above: call debit spread
    down_lean: float = 0.40             # model P(up) at or below: put debit spread

    # ---- strike placement, in multiples of the implied move ----
    short_mult: float = 1.0             # condor short strikes, debit spread short strike
    wing_mults: tuple = (0.0, 0.5)      # condor wings beyond the short: 0 = the next strike out, else extra moves
    strangle_mult: float = 0.5

    # ---- fills and costs ----
    fill_share: float = 0.5             # mid worsened by this share of each leg's half-spread, entering and exiting
    commission: float = 0.65            # $ per contract per leg, each way

    # ---- liquidity ----
    max_atm_spread_pct: float = 25.0    # ATM bid-ask spread, % of mid
    min_atm_oi: int = 100               # ATM call + put open interest
    wide_spread_pct: float = 10.0       # above this: "Wide spreads: use a limit order"

    # ---- chart ----
    swing_window: int = 5               # bars either side of a swing high or low
    swing_lookback: int = 252           # sessions (12 months)
    group_atr: float = 0.5              # levels within this many ATRs are grouped / count as confluence
    test_atr: float = 0.25              # an SMA test: price within this many ATRs, then a close back on the same side
    test_lookback: int = 126            # sessions (6 months) for SMA tests
    min_sma_tests: int = 2
    min_swing_touches: int = 3
    near_level_atr: float = 0.5         # sideways debit spreads need price this close to a hard level
    trend_slope_days: int = 20          # the 50 SMA must be higher (lower) than this many sessions ago

    # ---- exit plan ----
    tp_condor: float = 0.50             # share of the credit
    tp_debit_spread: float = 0.60       # share of max profit
    tp_long_vol: float = 0.50           # share of the debit
    tp_cap: float = 0.80                # of the best P&L within the 5th-95th percentile of simulated moves
    place_time: str = "09:45"
    check_time: str = "11:00"
    # entry plan: start at the mid, step toward the card's price, never past it
    entry_after: str = "10:00"          # skip the first half hour, when option spreads are widest
    entry_step: float = 0.05            # dollars per share per step
    entry_wait_min: int = 3             # minutes between steps
    exit_before_close_min: int = 15     # final exit 15 minutes before the close (3:45 PM on a normal day)
    check_before_close_min: int = 120   # on a half day the 11:00 check moves to at most 2 hours before the close
    flat_share: float = 0.5             # "no movement" = under this share of the implied move
    stop_atr: float = 0.25              # bounce stop: this many ATRs beyond the hard level
    min_gain_loss: float = 1.5          # bounce hold: gain / loss at least this

    # ---- page ----
    max_cards: int = 5
    scan_times: tuple = ("10:30", "15:00")   # scheduled scans, ET, on trading days (scan.bat + Task Scheduler)
    scan_minutes: int = 60               # a scheduled scan may start this late (GitHub Actions often runs late)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["wing_mults"] = list(self.wing_mults)
        d["scan_times"] = list(self.scan_times)
        return d

    @classmethod
    def from_dict(cls, d: dict | None) -> "Config":
        names = {f.name for f in fields(cls)}
        kw = {k: v for k, v in (d or {}).items() if k in names}
        for k in ("wing_mults", "scan_times"):
            if k in kw:
                kw[k] = tuple(kw[k])
        return cls(**kw)


CONFIG = Config()

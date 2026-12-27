"""Every adjustable threshold, with the defaults carried over from the reference notebooks."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields


MAX_DAYS_AHEAD = 42                     # about 2 months of trading days: the furthest a scan looks for reports


def _paper_defaults():
    from core.paper import DEFAULT_SIGNS, DEFAULT_WEIGHTS
    return DEFAULT_WEIGHTS, DEFAULT_SIGNS


@dataclass
class Settings:
    # ---- universe (scanner notebook, section 1) ----
    days_ahead: int = 3                 # trading days of the earnings calendar to scan (1 to MAX_DAYS_AHEAD)
    min_market_cap: float = 300e6       # skip companies smaller than this ($)
    min_price: float = 3.0              # skip stocks trading below this ($)
    max_tickers: int = 250              # cap on tickers pulled, largest market caps first
    lookback_years: int = 8             # how far back to look at past reports
    sameq_window_days: int = 45         # same quarter = within this many days of the same date in earlier years
    big_move_pct: float = 8.0           # a reaction of at least this % counts as a "hit" (display only)

    # ---- pricing inputs ----
    risk_free: float = 0.04             # annual risk-free rate for Black-Scholes
    rv_window: int = 60                 # sessions of realized vol for the fallback base volatility

    # ---- expected-move model ----
    min_moves: int = 8                  # fewer past moves than this = "not enough history", no model
    criterion: str = "AICc"             # "AICc", "AIC" or "BIC"
    n_sims: int = 20_000
    seed: int = 7
    n_boot: int = 200

    # ---- cheap / rich ----
    cheap_ratio: float = 0.8
    rich_ratio: float = 1.2

    # ---- strike placement (multiples of the implied move) ----
    strangle_mult: float = 0.5          # strangle strikes, reverse-condor long strikes
    short_mult: float = 1.0             # short strikes of verticals and condors, iron-fly wings
    wing_mult: float = 1.5              # condor long wings, reverse-condor short strikes

    # ---- fills and costs ----
    fill_share: float = 0.5             # pay mid plus this share of each leg's half-spread
    commission: float = 0.65            # $ per contract per leg, charged on entry and exit

    # ---- directional structures ----
    up_lean: float = 0.60               # P(up) at or above this adds a call debit spread
    down_lean: float = 0.40             # P(up) at or below this adds a put debit spread

    # ---- gates ----
    big_move_min_p_exceed: float = 0.45
    good_max_spread: float = 10.0       # ATM spread % for "Good"
    thin_max_spread: float = 25.0       # ATM spread % for "Thin"
    min_atm_oi: int = 100               # ATM call + put open interest
    show_untradeable: bool = False
    max_cards: int = 5

    # ---- options chain page (chain viewer notebook) ----
    chain_range_pct: float = 15.0
    chain_min_oi: int = 0
    chain_min_vol: int = 0
    chain_sort: str = "strike"

    # ---- unusual activity (chain viewer, cell 8) ----
    activity_expiries: int = 4
    activity_min_volume: int = 100
    activity_vol_oi: float = 1.0
    activity_min_premium: float = 25_000
    activity_top_n: int = 15

    # ---- short-straddle screener (Gallardo Loya paper) ----
    paper_min_price: float = 5.0
    paper_min_market_cap: float = 100e6
    paper_min_days: int = 7             # front expiry 7-45 calendar days after the announcement
    paper_max_days: int = 45
    paper_max_spread_pct: float = 15.0  # hide straddles whose bid-ask spread exceeds this % of premium
    paper_top: str = "Q1"               # "Q1" or "Q1+Q2"
    paper_weights: dict = field(default_factory=lambda: dict(_paper_defaults()[0]))
    paper_signs: dict = field(default_factory=lambda: dict(_paper_defaults()[1]))
    portfolio_size: float = 0.0         # for the sizing calculator; 0 = not set
    risk_pct: float = 1.0               # max loss per trade as % of portfolio, for the sizing calculator
    iv_watch_days: int = 7              # trading days ahead whose 30d ATM IV is logged (feeds the 5-session IV change)

    # ---- before / after earnings timing screens (Gao-Xing-Zhang 2018; Chung-Louis 2017) ----
    timing_on: bool = True              # run the light pre/post-earnings pass in each calendar scan
    timing_window_days: int = 15        # pre: reports 3..(3+15) sessions ahead; post: reported in the last 15 sessions
    timing_max_pre: int = 80            # cap on upcoming names in the light pass, largest market caps first
    timing_max_post: int = 60           # cap on names that just reported
    pre_entry_days: int = 3             # buy the straddle at the close this many sessions before the report date
    pre_max_spread_pct: float = 10.0    # hide pre-earnings straddles whose bid-ask spread exceeds this % of premium
    pre_min_features: int = 4           # of the 6 characteristics, how many must be available to score a name

    # ---- direction model ----
    ml_directional: bool = False        # let the direction model add debit spreads, only if it beat the baseline

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict | None) -> "Settings":
        names = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in (d or {}).items() if k in names})


DEFAULTS = Settings()

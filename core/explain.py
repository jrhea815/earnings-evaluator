"""Plain-language explanations for a card, built only from the card's own numbers: why the entry and exit times are
what they are, and what drove the trade. They describe how the rules produced the card; they are not advice."""
from __future__ import annotations

import pandas as pd

from core import trading_calendar as tc
from core.exitplan import fmt_time
from core.structures import CALL_SPREAD, CONDOR, PUT_SPREAD, STRADDLE, STRANGLE

TP_RULE = {
    CONDOR: "half of the credit you collected",
    CALL_SPREAD: "60% of the spread's max profit",
    PUT_SPREAD: "60% of the spread's max profit",
    STRADDLE: "half of what you paid",
    STRANGLE: "half of what you paid",
}


def _day(t) -> str:
    t = pd.Timestamp(t)
    return f"{t:%a %b} {t.day}"


def _clock(t) -> str:
    return fmt_time(pd.Timestamp(t), False)


def _usd(x: float, sign: bool = False) -> str:
    s = f"${abs(x):,.0f}"
    return ("+" if x >= 0 else "−") + s if sign else s


def _price(c: dict) -> str:
    n = c["net_fill"] / 100
    return f"pay ${n:,.2f} or less" if n > 0 else f"collect ${-n:,.2f} or more"


def entry(c: dict, cfg) -> list[tuple[str, str]]:
    """(label, text): when to place the order, at what limit price, and how to work it. Rules applied to the
    card's numbers; the card's price is the limit because the EV was worked out at it."""
    enter = pd.Timestamp(c["enter_by"]).tz_convert(tc.ET)
    day = enter.tz_localize(None).normalize()
    h, mi = map(int, cfg.entry_after.split(":"))
    start = pd.Timestamp(day).tz_localize(tc.ET) + pd.Timedelta(hours=h, minutes=mi)
    credit = c["net_fill"] < 0
    mid, lim = abs(c["net_mid"]) / 100, abs(c["net_fill"]) / 100
    steps = max(int(round(abs(lim - mid) / cfg.entry_step)), 0)
    legs = len(c.get("legs") or [])
    verb, toward = ("Sell", "down") if credit else ("Buy", "up")
    last_scan = cfg.scan_times[-1]
    lh, lm = map(int, last_scan.split(":"))
    scan_t = pd.Timestamp(day).tz_localize(tc.ET) + pd.Timedelta(hours=lh, minutes=lm + cfg.scan_minutes)
    out = [("When", f"Any session from now to {fmt_time(enter)} ET, between {_clock(start)} and "
                    f"{_clock(enter)}: the first half hour has the widest option spreads. On {_day(day)}, the "
                    f"{_clock(scan_t - pd.Timedelta(minutes=cfg.scan_minutes))} scan re-checks every card; if this "
                    f"one is still listed after it (about {_clock(scan_t)}), it still passes both rules with fresh "
                    f"quotes.")]
    out.append(("Order", f"One {legs}-leg order for the whole position ({verb.lower()} the "
                         f"{c['structure'].lower()} as one package), limit price only. Never enter the legs "
                         f"one at a time" + (": a short leg on its own would be a naked short option." if credit
                                             else ".")))
    if credit:
        price = f"Start at the mid credit, ${mid:,.2f}. The least you accept is ${lim:,.2f}."
    else:
        price = f"Start at the mid, ${mid:,.2f}. The most you pay is ${lim:,.2f}."
    out.append(("Limit price", f"{price} That's the card's price: every number on the card assumes it, and a worse "
                               f"fill makes the EV smaller than shown."))
    if steps:
        work = (f"If it hasn't filled in {cfg.entry_wait_min} minutes, move the limit {toward} ${cfg.entry_step:.2f}. "
                f"Repeat every {cfg.entry_wait_min} minutes; it takes {steps} step{'s' if steps != 1 else ''} to "
                f"reach ${lim:,.2f}. Stop there.")
    else:
        work = f"The mid and the card's price are the same, so leave the limit at ${lim:,.2f}."
    out.append(("Work it", f"{work} Not filled by {_clock(enter)} on {_day(day)}: no trade. Don't chase it past the "
                           f"card's price, and don't enter after the close."))
    out.append(("Size", f"Each position risks up to {_usd(c['max_loss'])} (the card's max loss, commissions "
                        f"included). Options can gap past any stop, so count the full max loss as at risk."))
    return out


def timing(c: dict, cfg) -> list[tuple[str, str]]:
    """(label, explanation) for Enter by, Place, Check and Final exit."""
    rep, p = c["report"], c["plan"]
    enter = pd.Timestamp(c["enter_by"]).tz_convert(tc.ET)
    react = pd.Timestamp(p["reaction_day"])
    base = enter.tz_localize(None).normalize()
    gap = (" (the market is closed on the days in between)"
           if rep["session"] == "before open" and (react - base).days > 1 else "")
    if rep["session"] == "before open":
        news = (f"{c['ticker']} reports {_day(rep['date'])} before the open, so the stock reacts at that morning's "
                f"open. The last close before the news is {_day(base)}{gap}.")
    else:
        news = (f"{c['ticker']} reports {_day(rep['date'])} after the close, so the stock reacts at the next open, "
                f"{_day(react)}. The last close before the news is {_day(base)}.")
    out = [("Enter by", f"{news} {_clock(enter)} leaves {cfg.exit_before_close_min} minutes to get filled "
                        f"before the close; once the market closes, the order can't fill until the news is out. "
                        f"Entering earlier is fine: the EV already includes the stock's ordinary drift from the scan "
                        f"to that close. Only enter if you can {_price(c)}: the EV was worked out at that price, and a "
                        f"worse fill shrinks it.")]
    tp = TP_RULE.get(c["structure"], "the take-profit rule")
    out.append((f"Place at {_clock(p['place'])}",
                f"Option spreads are widest and quotes jumpiest in the first minutes after the open. By "
                f"{_clock(p['place'])} they have usually settled, so the take-profit limit order goes in then. Its "
                f"price is {tp}, cut back if needed to 80% of the best result the simulations rate as realistic "
                f"(5th to 95th percentile of moves)."))
    flat = c["implied_pct"] * cfg.flat_share
    if c["structure"] == CONDOR:
        flat_why = ("For an iron condor that is the best case: the stock stayed put and the drop in option prices "
                    "after the news did the work, so the rule takes the win.")
    else:
        flat_why = ("You own options whose extra earnings value is already gone. If the move hasn't come by now, "
                    "waiting mostly costs time value, so the rule gets out.")
    out.append((f"Check at {_clock(p['check'])}",
                f"By {_clock(p['check'])} most of the reaction has usually played out. The test: is the stock within "
                f"half the implied move (±{flat:.1f}%) of its last close before the news? If so, the big move isn't "
                f"coming. {flat_why}"))
    final = pd.Timestamp(p["final_exit"]).tz_convert(tc.ET)
    close = tc.session_close(react)
    half = (f" {_day(react)} is a half day (the market closes at {_clock(close)}), so every time on this card moves "
            f"earlier.") if close.tz_convert(tc.ET).hour < 16 else ""
    hold = (f" The one exception is the hold described above, which has its own exit "
            f"{fmt_time(pd.Timestamp(p['hold_final_exit']))}.") if p.get("hold_final_exit") else ""
    out.append((f"Final exit {_clock(final)}",
                f"Every number on this card (EV, chance of profit, the EV range) is measured at the close of the "
                f"reaction day. Holding past it is a different trade that wasn't evaluated, and it carries overnight "
                f"gap risk. {_clock(final)} leaves {cfg.exit_before_close_min} minutes to get filled while quotes "
                f"are still tight.{hold}{half}"))
    return out


def drivers(c: dict, cfg) -> list[str]:
    """What drove the trade, in order: price vs history -> structure, direction, value after costs, how sure, chart,
    caveats."""
    s, ratio, n = c["structure"], c["ratio"], c["n_moves"]
    out = [f"**Price vs history.** Options price a {c['implied_pct']:.1f}% move by the reaction close. The model fit "
           f"to {n} past earnings reactions expects {c['expected_pct']:.1f}%. Implied ÷ expected = {ratio:.2f}."]
    sz = c.get("seasonal") or {}
    if sz.get("supported"):
        bigger = "more" if sz["scale"] > 1 else "less"
        out.append(f"**This quarter.** This quarter's reports moved {sz['sameq_avg']:.1f}% on average "
                   f"({sz['n_sameq']} reports) against {sz['other_avg']:.1f}% for the other quarters. The model's test "
                   f"favors sizing this report on that, so every simulated move is ×{sz['scale']:.2f} ({bigger} than "
                   f"the all-quarter fit). With only {sz['n_sameq']} reports behind it, the pattern can rest on one "
                   f"or two big moves; the EV range redoes the test on every resample, which is why it can be wide.")
    if s in (STRADDLE, STRANGLE):
        out.append(f"**Why a {s.lower()}.** Below {cfg.cheap_ratio:g}, options look cheap next to how much this stock "
                   f"usually moves on earnings, so the rule buys the move. The most you can lose is what you pay.")
    elif s == CONDOR:
        out.append(f"**Why an iron condor.** Above {cfg.rich_ratio:g}, options look expensive next to how much this "
                   f"stock usually moves, so the rule sells the move. The bought wings cap the loss; nothing is ever "
                   f"sold without protection.")
    else:
        lean = "up" if s == CALL_SPREAD else "down"
        need = f"{cfg.up_lean:.0%} or more" if s == CALL_SPREAD else f"{cfg.down_lean:.0%} or less"
        out.append(f"**Why a {s.lower()}.** The model puts the chance of an up move at {c['p_up']:.0%} (the rule needs "
                   f"{need} for a {lean} bet). A debit spread caps both the cost and the payoff.")
    spot, be = c["spot"], c.get("breakevens") or []
    if s in (STRADDLE, STRANGLE, CONDOR) and len(be) >= 2:
        lo, hi = min(be), max(be)
        where = "outside" if s != CONDOR else "between"
        out.append(f"**What has to happen.** At the reaction close the stock needs to be {where} ${lo:,.2f} and "
                   f"${hi:,.2f} ({(lo / spot - 1) * 100:+.1f}% / {(hi / spot - 1) * 100:+.1f}% from ${spot:,.2f}). "
                   f"Direction doesn't matter (chance of up {c['p_up']:.0%}).")
    elif be:
        out.append(f"**What has to happen.** The stock needs to close {'above' if s == CALL_SPREAD else 'below'} "
                   f"${be[0]:,.2f} on the reaction day ({(be[0] / spot - 1) * 100:+.1f}% from ${spot:,.2f}).")
    cost = c["ev_mid"] - c["ev"]
    odds = ("You lose more often than you win; the value comes from the larger wins when the stock moves a lot."
            if c["p_profit"] < 0.5 else
            "You win more often than you lose, but a loss is larger than a typical win.")
    out.append(f"**Value after costs.** EV {_usd(c['ev'], True)} per trade, {c['ev_per_risk']:.0%} of the max loss. "
               f"Spreads and commissions, entering and exiting, take {_usd(cost)} off (EV at mid prices "
               f"{_usd(c['ev_mid'], True)}). Chance of profit {c['p_profit']:.0%}. {odds}")
    sure = ("The low end is at or below zero, so the edge depends on which past moves you count. That's why it's "
            "marked Thin edge and ranked below trades without it." if c.get("thin_edge") else
            "Even the low end stays above zero.")
    out.append(f"**How sure.** The EV above comes from the model's simulations. Re-running the trade on the "
               f"stock's actual {n} past moves, resampled 200 times, puts EV between "
               f"{_usd(c['ev_lo'], True)} and {_usd(c['ev_hi'], True)}. {sure}")
    out.append(f"**Chart.** {c['chart_text']} The chart only passes or fails a trade; it never changes the numbers.")
    if c.get("implied_method") == "realized vol":
        out.append("**Caveat.** The option prices couldn't separate the earnings part of the move (common with stale "
                   "quotes when the market is closed), so the implied move comes from the last 60 days' realized "
                   "volatility instead. A market-hours scan will recheck it.")
    if c.get("wide_spreads"):
        out.append("**Caveat.** At least one leg's bid-ask spread is over 10% of its price: use a limit order, "
                   "never a market order.")
    return out

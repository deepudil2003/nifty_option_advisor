"""Strategy engine: choose a next-day option strategy for Nifty or Bank Nifty
based on the 3:20 PM market context.

The decision tree is documented in the plan; it is intentionally simple and
deterministic. Premiums are ESTIMATED via a documented heuristic in
``config.ATM_WEEKLY_PREMIUM_PCT`` — never rely on these numbers for live trades.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal

import config
from market_context import IndexContext, MarketContext


Direction = Literal["BULLISH", "BEARISH", "NEUTRAL"]
Action = Literal["BUY", "SELL"]
OptType = Literal["CE", "PE"]


# --------------------------------------------------------------------------- #
# Dataclasses
# --------------------------------------------------------------------------- #
@dataclass
class LegSpec:
    action: Action
    option_type: OptType
    strike: int
    premium_est: float
    role: str  # "long", "short", "wing_long", etc. (for display)


@dataclass
class TradePlan:
    name: str
    direction: Direction
    rationale: str
    legs: list[LegSpec]
    net_debit_or_credit: float   # per share; +debit, -credit
    max_profit: float            # per share
    max_loss: float              # per share
    entry_total: float           # absolute; per-share debit/credit x lot size
    stop_loss_premium: float     # per share
    target_premium: float        # per share
    risk_reward: float           # max_profit / max_loss
    capital_required: float      # margin or debit (approx, no brokerage)
    expiry_note: str
    lot_size: int
    strike_step: int


# --------------------------------------------------------------------------- #
# Strike helpers
# --------------------------------------------------------------------------- #
def _round_tick(x: float) -> float:
    """Round to nearest 0.05 (NSE option tick)."""
    return round(x / config.TICK_SIZE) * config.TICK_SIZE


def estimate_premium(spot: float, strike: int, option_type: OptType,
                     dte_days: int, strike_step: int) -> float:
    """Heuristic premium estimator (Black-Scholes-lite).

    Premium = (base * moneyness_factor) + intrinsic, floored at MIN_PREMIUM.
    base = ATM_WEEKLY_PREMIUM_PCT * spot * sqrt(dte_days / 7).
    Moneyness factor by steps away from ATM (0, 1, 2, 3+) from config.
    """
    if dte_days <= 0:
        dte_days = 1
    base = config.ATM_WEEKLY_PREMIUM_PCT * spot * math.sqrt(dte_days / 7.0)
    steps_away = int(round(abs(strike - spot) / strike_step)) if strike_step else 0
    factor = config.OTM_PREMIUM_FACTORS.get(min(steps_away, 3),
                                            config.OTM_PREMIUM_FACTORS[3])
    if option_type == "CE":
        intrinsic = max(0.0, spot - strike)
    else:
        intrinsic = max(0.0, strike - spot)
    premium = max(config.MIN_PREMIUM, base * factor) + intrinsic
    return _round_tick(premium)


# --------------------------------------------------------------------------- #
# Direction classification
# --------------------------------------------------------------------------- #
def _classify_direction(idx: IndexContext, vix_state: str) -> Direction:
    """Decide the trade direction from trend + intraday + momentum.

    The VIX is not gating direction (a high VIX uptrend is still an uptrend) —
    it only affects WHICH strategy under that direction is chosen (debit vs
    credit spread, iron condor vs fly).
    """
    if idx.daily_trend == "UP" and idx.intraday_trend == "UP":
        return "BULLISH"
    if idx.daily_trend == "DOWN" and idx.intraday_trend == "DOWN":
        return "BEARISH"
    return "NEUTRAL"


# --------------------------------------------------------------------------- #
# Decision tree
# --------------------------------------------------------------------------- #
def choose_strategy(market_ctx: MarketContext, idx: IndexContext,
                    strike_step: int) -> TradePlan:
    """Build the next-day TradePlan for one index.

    The plan returned is COMPLETE except for ``expiry_note`` which is added by
    ``build_trade_plan`` once DTE is known.
    """
    direction = _classify_direction(idx, market_ctx.vix_state)
    is_expiry = idx.is_expiry_day
    adx = idx.adx_14
    atr_pct = idx.atr_pct
    vix_state = market_ctx.vix_state

    if direction == "BULLISH":
        if is_expiry:
            return _long_call_plan(idx, strike_step, reason="expiry day -> directional long")
        if adx >= config.ADX_TREND and vix_state in ("LOW", "NORMAL"):
            return _bull_call_spread_plan(idx, strike_step,
                reason=f"ADX={adx:.1f} trending, VIX={market_ctx.vix} {vix_state}")
        return _bull_put_spread_plan(idx, strike_step,
            reason=f"ADX={adx:.1f} not strong enough for debit spread; use credit spread")

    if direction == "BEARISH":
        if is_expiry:
            return _long_put_plan(idx, strike_step, reason="expiry day -> directional long")
        if adx >= config.ADX_TREND:
            return _bear_put_spread_plan(idx, strike_step,
                reason=f"ADX={adx:.1f} trending")
        return _bear_call_spread_plan(idx, strike_step,
            reason=f"ADX={adx:.1f} not strong enough for debit spread; use credit spread")

    # NEUTRAL
    if is_expiry:
        return _iron_fly_plan(idx, strike_step, reason="expiry day -> iron fly")
    if atr_pct < config.ATR_PCT_LOW and vix_state in ("LOW", "NORMAL"):
        return _iron_condor_plan(idx, strike_step,
            reason=f"low vol (ATR%={atr_pct:.2f}) and VIX={market_ctx.vix} {vix_state}")
    return _iron_condor_plan(idx, strike_step,
        reason="neutral with elevated vol -> defined-risk strangle (iron condor)")


# --------------------------------------------------------------------------- #
# Builders for each strategy (plan only; premiums filled by build_trade_plan)
# --------------------------------------------------------------------------- #
def _long_call_plan(idx: IndexContext, step: int, reason: str) -> TradePlan:
    atm = market_context_round(idx.spot, step)
    return TradePlan(
        name="Long Call",
        direction="BULLISH",
        rationale=reason,
        legs=[LegSpec("BUY", "CE", atm, 0.0, "long")],
        net_debit_or_credit=0.0, max_profit=0.0, max_loss=0.0,
        entry_total=0.0, stop_loss_premium=0.0, target_premium=0.0,
        risk_reward=0.0, capital_required=0.0, expiry_note="",
        lot_size=config.NIFTY_LOT_SIZE if step == 50 else config.BANKNIFTY_LOT_SIZE,
        strike_step=step,
    )


def _long_put_plan(idx: IndexContext, step: int, reason: str) -> TradePlan:
    atm = market_context_round(idx.spot, step)
    return TradePlan(
        name="Long Put",
        direction="BEARISH",
        rationale=reason,
        legs=[LegSpec("BUY", "PE", atm, 0.0, "long")],
        net_debit_or_credit=0.0, max_profit=0.0, max_loss=0.0,
        entry_total=0.0, stop_loss_premium=0.0, target_premium=0.0,
        risk_reward=0.0, capital_required=0.0, expiry_note="",
        lot_size=config.NIFTY_LOT_SIZE if step == 50 else config.BANKNIFTY_LOT_SIZE,
        strike_step=step,
    )


def _bull_call_spread_plan(idx: IndexContext, step: int, reason: str) -> TradePlan:
    atm = market_context_round(idx.spot, step)
    above = atm + step * config.SPREAD_WIDTH_STEPS
    return TradePlan(
        name="Bull Call Spread",
        direction="BULLISH",
        rationale=reason,
        legs=[
            LegSpec("BUY", "CE", atm, 0.0, "long"),
            LegSpec("SELL", "CE", above, 0.0, "short"),
        ],
        net_debit_or_credit=0.0, max_profit=0.0, max_loss=0.0,
        entry_total=0.0, stop_loss_premium=0.0, target_premium=0.0,
        risk_reward=0.0, capital_required=0.0, expiry_note="",
        lot_size=config.NIFTY_LOT_SIZE if step == 50 else config.BANKNIFTY_LOT_SIZE,
        strike_step=step,
    )


def _bear_put_spread_plan(idx: IndexContext, step: int, reason: str) -> TradePlan:
    atm = market_context_round(idx.spot, step)
    below = atm - step * config.SPREAD_WIDTH_STEPS
    return TradePlan(
        name="Bear Put Spread",
        direction="BEARISH",
        rationale=reason,
        legs=[
            LegSpec("BUY", "PE", atm, 0.0, "long"),
            LegSpec("SELL", "PE", below, 0.0, "short"),
        ],
        net_debit_or_credit=0.0, max_profit=0.0, max_loss=0.0,
        entry_total=0.0, stop_loss_premium=0.0, target_premium=0.0,
        risk_reward=0.0, capital_required=0.0, expiry_note="",
        lot_size=config.NIFTY_LOT_SIZE if step == 50 else config.BANKNIFTY_LOT_SIZE,
        strike_step=step,
    )


def _bull_put_spread_plan(idx: IndexContext, step: int, reason: str) -> TradePlan:
    atm = market_context_round(idx.spot, step)
    short_strike = atm - step * config.SPREAD_WIDTH_STEPS
    long_strike = short_strike - step * config.SPREAD_WIDTH_STEPS
    return TradePlan(
        name="Bull Put Spread",
        direction="BULLISH",
        rationale=reason,
        legs=[
            LegSpec("SELL", "PE", short_strike, 0.0, "short"),
            LegSpec("BUY", "PE", long_strike, 0.0, "wing_long"),
        ],
        net_debit_or_credit=0.0, max_profit=0.0, max_loss=0.0,
        entry_total=0.0, stop_loss_premium=0.0, target_premium=0.0,
        risk_reward=0.0, capital_required=0.0, expiry_note="",
        lot_size=config.NIFTY_LOT_SIZE if step == 50 else config.BANKNIFTY_LOT_SIZE,
        strike_step=step,
    )


def _bear_call_spread_plan(idx: IndexContext, step: int, reason: str) -> TradePlan:
    atm = market_context_round(idx.spot, step)
    short_strike = atm + step * config.SPREAD_WIDTH_STEPS
    long_strike = short_strike + step * config.SPREAD_WIDTH_STEPS
    return TradePlan(
        name="Bear Call Spread",
        direction="BEARISH",
        rationale=reason,
        legs=[
            LegSpec("SELL", "CE", short_strike, 0.0, "short"),
            LegSpec("BUY", "CE", long_strike, 0.0, "wing_long"),
        ],
        net_debit_or_credit=0.0, max_profit=0.0, max_loss=0.0,
        entry_total=0.0, stop_loss_premium=0.0, target_premium=0.0,
        risk_reward=0.0, capital_required=0.0, expiry_note="",
        lot_size=config.NIFTY_LOT_SIZE if step == 50 else config.BANKNIFTY_LOT_SIZE,
        strike_step=step,
    )


def _iron_condor_plan(idx: IndexContext, step: int, reason: str) -> TradePlan:
    atm = market_context_round(idx.spot, step)
    short_ce = atm + step * config.SPREAD_WIDTH_STEPS
    long_ce = short_ce + step * config.SPREAD_WIDTH_STEPS
    short_pe = atm - step * config.SPREAD_WIDTH_STEPS
    long_pe = short_pe - step * config.SPREAD_WIDTH_STEPS
    return TradePlan(
        name="Iron Condor",
        direction="NEUTRAL",
        rationale=reason,
        legs=[
            LegSpec("SELL", "PE", short_pe, 0.0, "short"),
            LegSpec("BUY", "PE", long_pe, 0.0, "wing_long"),
            LegSpec("SELL", "CE", short_ce, 0.0, "short"),
            LegSpec("BUY", "CE", long_ce, 0.0, "wing_long"),
        ],
        net_debit_or_credit=0.0, max_profit=0.0, max_loss=0.0,
        entry_total=0.0, stop_loss_premium=0.0, target_premium=0.0,
        risk_reward=0.0, capital_required=0.0, expiry_note="",
        lot_size=config.NIFTY_LOT_SIZE if step == 50 else config.BANKNIFTY_LOT_SIZE,
        strike_step=step,
    )


def _iron_fly_plan(idx: IndexContext, step: int, reason: str) -> TradePlan:
    atm = market_context_round(idx.spot, step)
    wing_ce = atm + step
    wing_pe = atm - step
    return TradePlan(
        name="Iron Fly",
        direction="NEUTRAL",
        rationale=reason,
        legs=[
            LegSpec("SELL", "CE", atm, 0.0, "short"),
            LegSpec("BUY", "CE", wing_ce, 0.0, "wing_long"),
            LegSpec("SELL", "PE", atm, 0.0, "short"),
            LegSpec("BUY", "PE", wing_pe, 0.0, "wing_long"),
        ],
        net_debit_or_credit=0.0, max_profit=0.0, max_loss=0.0,
        entry_total=0.0, stop_loss_premium=0.0, target_premium=0.0,
        risk_reward=0.0, capital_required=0.0, expiry_note="",
        lot_size=config.NIFTY_LOT_SIZE if step == 50 else config.BANKNIFTY_LOT_SIZE,
        strike_step=step,
    )


def market_context_round(spot: float, step: int) -> int:
    from market_context import round_to_strike
    return round_to_strike(spot, step)


# --------------------------------------------------------------------------- #
# Fill premiums, SL, target, R:R
# --------------------------------------------------------------------------- #
def build_trade_plan(plan: TradePlan, spot: float, step: int,
                     dte_days: int, is_expiry: bool,
                     expiry_date) -> TradePlan:
    """Populate the plan with estimated premiums, SL, target, R:R, expiry_note."""
    # 1. Fill premiums for every leg
    for leg in plan.legs:
        leg.premium_est = estimate_premium(spot, leg.strike, leg.option_type,
                                           dte_days, step)

    buys = sum(l.premium_est for l in plan.legs if l.action == "BUY")
    sells = sum(l.premium_est for l in plan.legs if l.action == "SELL")
    net = buys - sells  # +debit, -credit

    # 2. Strike widths
    long_strikes = [l.strike for l in plan.legs if l.action == "BUY" and l.role == "long"]
    short_strikes = [l.strike for l in plan.legs if l.action == "SELL" and l.role == "short"]
    wing_long_strikes = [l.strike for l in plan.legs if l.role == "wing_long"]

    # 3. Per-strategy SL/target
    name = plan.name
    if name in ("Bull Call Spread", "Bear Put Spread"):
        # Debit spread
        wing = step * config.SPREAD_WIDTH_STEPS
        max_profit = wing - net
        max_loss = net
        target_premium = net + 0.5 * max_profit
        stop_premium = net * 1.5
    elif name in ("Long Call", "Long Put"):
        # Naked long
        max_profit = float("inf")
        max_loss = net
        target_premium = net * 2.0
        stop_premium = net * 0.5
    elif name in ("Bull Put Spread", "Bear Call Spread"):
        # Credit spread
        wing = step * config.SPREAD_WIDTH_STEPS
        max_profit = -net  # credit received
        max_loss = wing - max_profit
        target_premium = -net - 0.5 * max_profit  # close at 50% of credit remaining
        stop_premium = -net + 2.0 * max_profit    # loss = 2x credit
    elif name == "Iron Condor":
        # 4-leg credit
        ce_wing = abs(short_strikes[0] - wing_long_strikes[1]) if len(short_strikes) >= 1 and len(wing_long_strikes) >= 2 else step
        pe_wing = abs(short_strikes[0] - wing_long_strikes[0]) if len(short_strikes) >= 1 and len(wing_long_strikes) >= 1 else step
        wider_wing = max(ce_wing, pe_wing)
        max_profit = -net
        max_loss = wider_wing - max_profit
        target_premium = -net - 0.5 * max_profit
        stop_premium = -net + 2.0 * max_profit
    elif name == "Iron Fly":
        # 4-leg credit, equal wings
        wing = step
        max_profit = -net
        max_loss = wing - max_profit
        target_premium = -net - 0.5 * max_profit
        stop_premium = -net + 2.0 * max_profit
    else:
        raise ValueError(f"Unknown strategy: {name}")

    plan.net_debit_or_credit = round(net, 2)
    warning = ""
    # Sanity: if the heuristic gave a debit larger than the spread width, the
    # spread is degenerate. Clamp max_profit at 0 and flag the issue.
    if name in ("Bull Call Spread", "Bear Put Spread") and max_profit < 0:
        max_profit = 0.0
        warning = "  [WARNING: heuristic premium exceeds spread width; verify on broker]"
    elif name in ("Bull Put Spread", "Bear Call Spread", "Iron Condor", "Iron Fly") and max_loss < 0:
        max_loss = 0.0
        warning = "  [WARNING: heuristic premium produced invalid spread; verify on broker]"

    plan.max_profit = round(max_profit, 2) if max_profit != float("inf") else float("inf")
    plan.max_loss = round(max_loss, 2)
    plan.stop_loss_premium = round(stop_premium, 2)
    plan.target_premium = round(target_premium, 2)
    plan.risk_reward = round(plan.max_profit / plan.max_loss, 2) if plan.max_loss > 0 and plan.max_profit != float("inf") else 0.0
    plan.entry_total = round(net * plan.lot_size, 2)
    plan.capital_required = round(max(plan.max_loss, abs(net)) * plan.lot_size, 2)
    plan.expiry_note = f"Weekly expiry {expiry_date.isoformat()} ({'Thu' if expiry_date.weekday() == 3 else 'Wed'})" + warning
    return plan

"""Strategy engine: decision tree and trade plan math."""
from datetime import date

import pytest

import config
from data import make_synthetic_daily
from market_context import (
    IndexContext,
    MarketContext,
    build_market_context,
)
from strategy_engine import (
    build_trade_plan,
    choose_strategy,
)


def _ctx(direction: str, vix: float, adx: float, atr_pct: float,
         is_expiry: bool = False, spot: float = 25000.0) -> MarketContext:
    """Build a MarketContext with a single override-able index and a fixed vix."""
    nifty = IndexContext(
        symbol="^NSEI", spot=spot, spot_open=spot * 0.995, spot_prev_close=spot * 0.99,
        change_pct=0.5,
        ema_20=spot * 0.99, ema_50=spot * 0.98, ema_200=spot * 0.97,
        rsi_14=55.0, rsi_2=10.0, atr_14=spot * 0.012, atr_pct=atr_pct,
        adx_14=adx, plus_di=20.0, minus_di=15.0,
        daily_trend=("UP" if direction == "BULLISH" else "DOWN" if direction == "BEARISH" else "FLAT"),
        intraday_trend=("UP" if direction == "BULLISH" else "DOWN" if direction == "BEARISH" else "FLAT"),
        candle_type="BULL" if direction == "BULLISH" else "BEAR",
        range_pct_of_atr=0.8, is_expiry_day=is_expiry, bars_used=75,
    )
    bn = IndexContext(
        symbol="^NSEBANK", spot=spot + 26000, spot_open=(spot + 26000) * 0.995,
        spot_prev_close=(spot + 26000) * 0.99, change_pct=0.5,
        ema_20=(spot + 26000) * 0.99, ema_50=(spot + 26000) * 0.98, ema_200=(spot + 26000) * 0.97,
        rsi_14=55.0, rsi_2=10.0, atr_14=(spot + 26000) * 0.012, atr_pct=atr_pct,
        adx_14=adx, plus_di=20.0, minus_di=15.0,
        daily_trend=("UP" if direction == "BULLISH" else "DOWN" if direction == "BEARISH" else "FLAT"),
        intraday_trend=("UP" if direction == "BULLISH" else "DOWN" if direction == "BEARISH" else "FLAT"),
        candle_type="BULL" if direction == "BULLISH" else "BEAR",
        range_pct_of_atr=0.8, is_expiry_day=is_expiry, bars_used=75,
    )
    if vix < config.VIX_LOW:
        vix_state = "LOW"
    elif vix < config.VIX_MID:
        vix_state = "NORMAL"
    elif vix < config.VIX_HIGH:
        vix_state = "CAUTION"
    else:
        vix_state = "HIGH"
    return MarketContext(nifty=nifty, banknifty=bn, vix=vix, vix_state=vix_state, data_quality="INTRADAY")


# --------------------------------------------------------------------------- #
# Decision tree
# --------------------------------------------------------------------------- #
def test_bullish_strong_trend_picks_bull_call_spread():
    ctx = _ctx("BULLISH", vix=12.0, adx=30.0, atr_pct=0.8)
    plan = choose_strategy(ctx, ctx.nifty, 50)
    assert plan.name == "Bull Call Spread"
    assert plan.direction == "BULLISH"
    assert len(plan.legs) == 2
    assert plan.legs[0].action == "BUY"
    assert plan.legs[1].action == "SELL"


def test_bullish_no_expiry_low_vix_picks_bull_put_spread():
    ctx = _ctx("BULLISH", vix=18.0, adx=15.0, atr_pct=0.8)
    plan = choose_strategy(ctx, ctx.nifty, 50)
    assert plan.name == "Bull Put Spread"
    assert plan.legs[0].action == "SELL"


def test_bullish_expiry_day_picks_long_call():
    ctx = _ctx("BULLISH", vix=12.0, adx=30.0, atr_pct=0.8, is_expiry=True)
    plan = choose_strategy(ctx, ctx.nifty, 50)
    assert plan.name == "Long Call"
    assert len(plan.legs) == 1
    assert plan.legs[0].action == "BUY"


def test_bearish_strong_trend_picks_bear_put_spread():
    ctx = _ctx("BEARISH", vix=22.0, adx=30.0, atr_pct=1.0)
    plan = choose_strategy(ctx, ctx.nifty, 50)
    assert plan.name == "Bear Put Spread"
    assert plan.legs[0].action == "BUY"
    assert plan.legs[1].action == "SELL"


def test_bearish_weak_adx_picks_bear_call_spread():
    ctx = _ctx("BEARISH", vix=22.0, adx=15.0, atr_pct=1.0)
    plan = choose_strategy(ctx, ctx.nifty, 50)
    assert plan.name == "Bear Call Spread"
    assert plan.legs[0].action == "SELL"


def test_neutral_low_vol_picks_iron_condor():
    ctx = _ctx("NEUTRAL", vix=12.0, adx=15.0, atr_pct=0.4)
    plan = choose_strategy(ctx, ctx.nifty, 50)
    assert plan.name == "Iron Condor"
    assert len(plan.legs) == 4


def test_neutral_high_vol_still_iron_condor():
    """Defined-risk strangle (iron condor) is the default neutral."""
    ctx = _ctx("NEUTRAL", vix=20.0, adx=18.0, atr_pct=1.0)
    plan = choose_strategy(ctx, ctx.nifty, 50)
    assert plan.name == "Iron Condor"


def test_neutral_expiry_day_picks_iron_fly():
    ctx = _ctx("NEUTRAL", vix=15.0, adx=15.0, atr_pct=0.5, is_expiry=True)
    plan = choose_strategy(ctx, ctx.nifty, 50)
    assert plan.name == "Iron Fly"
    assert len(plan.legs) == 4


# --------------------------------------------------------------------------- #
# Trade plan math
# --------------------------------------------------------------------------- #
def test_build_trade_plan_bull_call_spread_math():
    ctx = _ctx("BULLISH", vix=12.0, adx=30.0, atr_pct=0.8)
    plan = choose_strategy(ctx, ctx.nifty, 50)
    plan = build_trade_plan(plan, ctx.nifty.spot, 50, dte_days=3,
                            is_expiry=False, expiry_date=date(2026, 7, 9))
    # Debit spread: max loss = net debit
    assert plan.max_loss > 0
    assert plan.net_debit_or_credit > 0  # debit
    # Max profit = wing (50) - debit
    assert abs(plan.max_profit - (50 - plan.net_debit_or_credit)) < 0.5
    # R:R = profit / loss
    assert plan.risk_reward > 0
    assert plan.entry_total > 0


def test_build_trade_plan_long_call_math():
    ctx = _ctx("BULLISH", vix=12.0, adx=30.0, atr_pct=0.8, is_expiry=True)
    plan = choose_strategy(ctx, ctx.nifty, 50)
    plan = build_trade_plan(plan, ctx.nifty.spot, 50, dte_days=1,
                            is_expiry=True, expiry_date=date(2026, 7, 9))
    assert plan.name == "Long Call"
    assert plan.max_profit == float("inf")
    assert plan.max_loss == plan.net_debit_or_credit  # naked long


def test_build_trade_plan_bull_put_spread_math():
    ctx = _ctx("BULLISH", vix=18.0, adx=15.0, atr_pct=0.8)
    plan = choose_strategy(ctx, ctx.nifty, 50)
    plan = build_trade_plan(plan, ctx.nifty.spot, 50, dte_days=3,
                            is_expiry=False, expiry_date=date(2026, 7, 9))
    assert plan.name == "Bull Put Spread"
    # Credit spread: net should be negative (credit)
    assert plan.net_debit_or_credit < 0
    assert plan.max_profit == -plan.net_debit_or_credit  # credit received
    assert plan.max_loss > 0


def test_build_trade_plan_iron_condor_math():
    ctx = _ctx("NEUTRAL", vix=12.0, adx=15.0, atr_pct=0.4)
    plan = choose_strategy(ctx, ctx.nifty, 50)
    plan = build_trade_plan(plan, ctx.nifty.spot, 50, dte_days=3,
                            is_expiry=False, expiry_date=date(2026, 7, 9))
    assert plan.name == "Iron Condor"
    assert plan.net_debit_or_credit < 0  # net credit
    assert plan.max_profit == -plan.net_debit_or_credit
    assert plan.max_loss > 0
    assert plan.risk_reward > 0

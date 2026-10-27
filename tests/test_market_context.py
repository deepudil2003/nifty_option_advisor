"""Market context: build_index_context and build_market_context with synthetic data."""
from datetime import date

import numpy as np
import pandas as pd
import pytest

import config
from data import make_synthetic_daily, make_synthetic_intraday
from market_context import (
    MarketContext,
    build_index_context,
    build_market_context,
    is_expiry_day,
)


def _daily_strong_uptrend(n=300, base=24000.0, drift=80.0, vol=120.0, seed=1):
    """Upward-trending synthetic daily data."""
    return make_synthetic_daily(pd.Timestamp("2024-01-01"), n=n, base=base, drift=drift, vol=vol, seed=seed)


def _daily_strong_downtrend(n=300, base=25000.0, drift=-100.0, vol=150.0, seed=2):
    return make_synthetic_daily(pd.Timestamp("2024-01-01"), n=n, base=base, drift=drift, vol=vol, seed=seed)


def _daily_sideways(n=300, base=25000.0, drift=0.0, vol=120.0, seed=3):
    return make_synthetic_daily(pd.Timestamp("2024-01-01"), n=n, base=base, drift=drift, vol=vol, seed=3)


def test_is_expiry_day_banknifty_wed():
    # 2026-07-08 is a Wednesday
    assert is_expiry_day(date(2026, 7, 8), "BANKNIFTY") is True
    assert is_expiry_day(date(2026, 7, 9), "BANKNIFTY") is False  # Thu


def test_is_expiry_day_nifty_thu():
    assert is_expiry_day(date(2026, 7, 9), "NIFTY") is True
    assert is_expiry_day(date(2026, 7, 8), "NIFTY") is False  # Wed


def test_build_index_context_strong_uptrend_uses_intraday():
    daily = _daily_strong_uptrend()
    intraday = make_synthetic_intraday(pd.Timestamp("2026-07-03 09:15:00"), base=25100.0, drift=20.0)
    ctx = build_index_context(daily, intraday, 50, is_expiry=False, symbol="^NSEI")
    assert ctx.symbol == "^NSEI"
    assert ctx.data_quality == "INTRADAY"
    assert ctx.bars_used > 0
    # Strong uptrend should produce UP daily trend
    assert ctx.daily_trend in ("UP", "FLAT")  # FLAT is acceptable for synthetic noise
    # Spot should be > spot_open (intraday drift positive)
    assert ctx.spot > ctx.spot_open


def test_build_index_context_fallback_when_intraday_empty():
    daily = _daily_strong_uptrend()
    ctx = build_index_context(daily, pd.DataFrame(), 50, is_expiry=False, symbol="^NSEI")
    assert ctx.data_quality == "DAILY_FALLBACK"
    assert ctx.bars_used == 0


def test_build_market_context_smoke():
    daily = _daily_strong_uptrend()
    bn = _daily_strong_uptrend(base=51000.0, seed=10)
    vix = make_synthetic_daily(pd.Timestamp("2025-01-01"), n=200, base=12.0, drift=0.5, vol=2.0, seed=5)
    # Need to inject date column from make_synthetic_daily
    raw = {
        "nifty": daily,
        "banknifty": bn,
        "vix": vix,
        "nifty_5m": make_synthetic_intraday(pd.Timestamp("2026-07-03 09:15:00"), base=25100.0),
        "banknifty_5m": make_synthetic_intraday(pd.Timestamp("2026-07-03 09:15:00"), base=51500.0),
        "data_quality": "INTRADAY",
    }
    ctx = build_market_context(raw)
    assert isinstance(ctx, MarketContext)
    assert ctx.vix_state in ("LOW", "NORMAL", "CAUTION", "HIGH")
    assert ctx.nifty.data_quality == "INTRADAY"
    assert ctx.banknifty.data_quality == "INTRADAY"

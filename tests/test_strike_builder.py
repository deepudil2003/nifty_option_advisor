"""Strike builder & helpers."""
from datetime import date

import pytest

import config
from market_context import (
    next_weekly_expiry,
    round_to_strike,
)


def test_round_to_strike_nifty():
    # Step 50 — Nifty
    assert round_to_strike(24517.5, 50) == 24500
    assert round_to_strike(24540.0, 50) == 24550
    assert round_to_strike(24575.0, 50) == 24600


def test_round_to_strike_banknifty():
    # Step 100 — Bank Nifty
    assert round_to_strike(51234.0, 100) == 51200
    assert round_to_strike(51260.0, 100) == 51300
    assert round_to_strike(51250.0, 100) == 51300  # banker's rounding edge


def test_next_weekly_expiry_banknifty_wed():
    # 2026-07-06 is a Monday
    assert next_weekly_expiry(date(2026, 7, 6), "BANKNIFTY") == date(2026, 7, 8)   # Wed
    assert next_weekly_expiry(date(2026, 7, 8), "BANKNIFTY") == date(2026, 7, 8)   # same Wed
    assert next_weekly_expiry(date(2026, 7, 9), "BANKNIFTY") == date(2026, 7, 15)  # next Wed


def test_next_weekly_expiry_nifty_thu():
    # 2026-07-06 is Monday
    assert next_weekly_expiry(date(2026, 7, 6), "NIFTY") == date(2026, 7, 9)   # Thu
    assert next_weekly_expiry(date(2026, 7, 9), "NIFTY") == date(2026, 7, 9)   # same Thu
    assert next_weekly_expiry(date(2026, 7, 10), "NIFTY") == date(2026, 7, 16)  # next Thu

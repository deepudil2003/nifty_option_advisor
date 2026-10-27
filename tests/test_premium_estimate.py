"""Premium estimator sanity tests."""
import pytest

import config
from strategy_engine import estimate_premium


def test_atm_call_premium_dte3():
    """ATM call on 25000 spot, dte=3 -> 0.4% * 25000 * sqrt(3/7) ~= 65.5."""
    p = estimate_premium(25000, 25000, "CE", dte_days=3, strike_step=50)
    assert 55 <= p <= 80, f"expected ~65, got {p}"


def test_atm_put_premium_dte3():
    p = estimate_premium(25000, 25000, "PE", dte_days=3, strike_step=50)
    assert 55 <= p <= 80, f"expected ~65, got {p}"


def test_otm_call_cheaper_than_atm():
    atm = estimate_premium(25000, 25000, "CE", 3, 50)
    otm1 = estimate_premium(25000, 25050, "CE", 3, 50)  # 1 step OTM
    otm2 = estimate_premium(25000, 25100, "CE", 3, 50)  # 2 steps OTM
    assert otm1 < atm
    assert otm2 < otm1


def test_intrinsic_for_itm_call():
    """ITM call should include intrinsic = spot - strike."""
    p = estimate_premium(25100, 25000, "CE", 3, 50)  # 100 ITM call
    # base ~114 * 1.0 (ATM moneyness is 2 steps away) + 100 intrinsic = ~214
    assert p >= 100, f"expected >= 100 (intrinsic), got {p}"


def test_floor_premium():
    """Deep OTM should not be less than MIN_PREMIUM (Rs 0.50)."""
    p = estimate_premium(25000, 27000, "CE", 3, 50)  # way OTM
    assert p >= config.MIN_PREMIUM


def test_zero_dte_floors_to_one():
    """DTE=0 should be treated as 1 to avoid math domain error."""
    p = estimate_premium(25000, 25000, "CE", 0, 50)
    assert p > 0


def test_tick_rounding():
    """All premiums should be multiples of 0.05."""
    for spot in (24000, 25000, 51000):
        for strike in (spot - 200, spot - 100, spot, spot + 100, spot + 200):
            for dte in (1, 3, 7):
                p = estimate_premium(spot, strike, "CE", dte, 50)
                # round-trip through 0.05 multiple check
                assert abs(p / 0.05 - round(p / 0.05)) < 1e-6

"""Pipeline self-test: inject synthetic 'strong uptrend' data so the full
pipeline runs end-to-end and produces a deterministic recommendation.

This is run by hand with:
    C:\\Python312\\python.exe _smoke_test.py

Writes a sample report to output/.
"""
import runpy
import sys
from datetime import date, datetime

import pandas as pd
import numpy as np

# 1. Patch today to Friday 2026-07-03 (after market) BEFORE main.py runs.
_FAKE_TODAY = date(2026, 7, 3)
_REAL_TODAY = datetime.now().date()


def _patched_date():
    return _FAKE_TODAY


# 2. Synthetic data factories
def _synthetic_daily(n=300, base=25000.0, drift=80.0, vol=150.0, seed=1):
    rng = np.random.default_rng(seed)
    dates = pd.bdate_range(pd.Timestamp("2024-01-01"), periods=n)
    closes = base + np.cumsum(rng.normal(drift / n, vol / np.sqrt(n), n))
    highs = closes + rng.uniform(0, vol, n)
    lows = closes - rng.uniform(0, vol, n)
    opens = closes + rng.normal(0, vol / 4, n)
    volumes = rng.integers(100_000, 1_000_000, n)
    return pd.DataFrame({
        "date": dates, "open": opens, "high": highs, "low": lows,
        "close": closes, "volume": volumes,
    })


def _synthetic_intraday(date_, base, drift=10.0, vol=30.0, seed=1):
    rng = np.random.default_rng(seed)
    times = pd.date_range(
        start=date_.replace(hour=9, minute=15),
        end=date_.replace(hour=15, minute=30),
        freq="5min",
    )
    n = len(times)
    closes = base + np.cumsum(rng.normal(drift / n, vol / np.sqrt(n), n))
    highs = closes + rng.uniform(0, vol / 2, n)
    lows = closes - rng.uniform(0, vol / 2, n)
    opens = closes + rng.normal(0, vol / 4, n)
    volumes = rng.integers(50_000, 200_000, n)
    return pd.DataFrame({
        "Datetime": times, "open": opens, "high": highs, "low": lows,
        "close": closes, "volume": volumes,
    })


def fake_get_all_context():
    fake_dt = pd.Timestamp(2026, 7, 3, 15, 30, 0).to_pydatetime()
    return {
        "nifty": _synthetic_daily(base=25100.0, drift=80.0, seed=11),
        "banknifty": _synthetic_daily(base=51500.0, drift=200.0, seed=22),
        "vix": _synthetic_daily(n=200, base=11.0, drift=0.0, vol=1.5, seed=33),
        "nifty_5m": _synthetic_intraday(fake_dt, base=25250.0, drift=10.0, seed=44),
        "banknifty_5m": _synthetic_intraday(fake_dt, base=51800.0, drift=20.0, seed=55),
        "data_quality": "INTRADAY",
    }


# 3. Wrap the pipeline: bypass is_trading_day, replace the data fetcher.
import main as main_mod

# Make every day a trading day
main_mod.holidays.is_trading_day = lambda d=None: True

# Replace the fetcher
main_mod.data.get_all_context = fake_get_all_context

# Replace datetime.now() inside the pipeline namespace
from datetime import datetime as _datetime_cls
import types

_fake_datetime = types.SimpleNamespace()
_fake_datetime.datetime = _datetime_cls


def _patched_now(tz=None):
    return _datetime_cls.combine(_FAKE_TODAY, _datetime_cls.min.time())


# Easier: write a new pipeline entry that uses our overridden today
def _patched_run():
    """Run the pipeline with a hard-coded 'today' and synthetic data."""
    from datetime import datetime as _dt
    import time
    from datetime import date as _date

    # Override main_pipeline's now() output by direct call
    today = _FAKE_TODAY
    print(f"Smoke test running for: {today}")

    raw = fake_get_all_context()
    print(f"Data quality: {raw['data_quality']}")

    import market_context
    ctx = market_context.build_market_context(raw)
    print(f"VIX: {ctx.vix} ({ctx.vix_state})")
    print(f"Nifty spot: {ctx.nifty.spot}  trend={ctx.nifty.daily_trend}/{ctx.nifty.intraday_trend}  ADX={ctx.nifty.adx_14:.1f}")
    print(f"BankNifty spot: {ctx.banknifty.spot}  trend={ctx.banknifty.daily_trend}/{ctx.banknifty.intraday_trend}  ADX={ctx.banknifty.adx_14:.1f}")

    expiry_n = market_context.next_weekly_expiry(today, "NIFTY")
    expiry_b = market_context.next_weekly_expiry(today, "BANKNIFTY")
    dte_n = max((expiry_n - today).days, 1)
    dte_b = max((expiry_b - today).days, 1)
    print(f"NIFTY expiry {expiry_n} (DTE {dte_n}); BANKNIFTY expiry {expiry_b} (DTE {dte_b})")

    import config
    import strategy_engine
    nifty_plan = strategy_engine.choose_strategy(ctx, ctx.nifty, config.NIFTY_STRIKE_STEP)
    bn_plan = strategy_engine.choose_strategy(ctx, ctx.banknifty, config.BANKNIFTY_STRIKE_STEP)
    nifty_plan = strategy_engine.build_trade_plan(
        nifty_plan, ctx.nifty.spot, config.NIFTY_STRIKE_STEP, dte_n,
        ctx.nifty.is_expiry_day, expiry_n,
    )
    bn_plan = strategy_engine.build_trade_plan(
        bn_plan, ctx.banknifty.spot, config.BANKNIFTY_STRIKE_STEP, dte_b,
        ctx.banknifty.is_expiry_day, expiry_b,
    )

    print(f"\nNIFTY strategy: {nifty_plan.name} ({nifty_plan.direction})")
    print(f"  Legs: {[(l.action, l.option_type, l.strike, l.premium_est) for l in nifty_plan.legs]}")
    print(f"  Net: {'Debit' if nifty_plan.net_debit_or_credit > 0 else 'Credit'} Rs {abs(nifty_plan.net_debit_or_credit):.2f}/share")
    print(f"  Max profit Rs {nifty_plan.max_profit:.2f}; Max loss Rs {nifty_plan.max_loss:.2f}; R:R {nifty_plan.risk_reward:.2f}")
    print(f"  SL Rs {nifty_plan.stop_loss_premium:.2f}; Target Rs {nifty_plan.target_premium:.2f}")

    print(f"\nBANKNIFTY strategy: {bn_plan.name} ({bn_plan.direction})")
    print(f"  Legs: {[(l.action, l.option_type, l.strike, l.premium_est) for l in bn_plan.legs]}")
    print(f"  Net: {'Debit' if bn_plan.net_debit_or_credit > 0 else 'Credit'} Rs {abs(bn_plan.net_debit_or_credit):.2f}/share")
    print(f"  Max profit Rs {bn_plan.max_profit:.2f}; Max loss Rs {bn_plan.max_loss:.2f}; R:R {bn_plan.risk_reward:.2f}")
    print(f"  SL Rs {bn_plan.stop_loss_premium:.2f}; Target Rs {bn_plan.target_premium:.2f}")

    import output_writer
    report = output_writer.AdvisorReport(
        run_timestamp=datetime.now().isoformat(timespec="seconds"),
        data_source=raw["data_quality"].lower().replace("_", " "),
        nifty_plan=nifty_plan,
        banknifty_plan=bn_plan,
        market_context=ctx,
        disclaimer=config.DISCLAIMER,
    )
    txt = output_writer.write_text_report(report)
    js = output_writer.write_json_report(report)
    print(f"\nWrote {txt}")
    print(f"Wrote {js}")


if __name__ == "__main__":
    _patched_run()

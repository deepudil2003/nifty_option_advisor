"""Index data fetch for Nifty 50, Bank Nifty, and India VIX.

For daily candles we reuse the patched yfinance (``yf_patch`` from the launcher
monkey-patches ``Ticker.history`` to a direct Yahoo chart-v8 HTTP call).

For 5-minute intraday we call raw ``yfinance.Ticker.history(period=..., interval=...)``
because the existing patch only handles the daily chart-v8 endpoint. Two
intraday calls per run is light enough that the regular endpoint is fine.

Each fetch is wrapped in try/except so a single failure does not abort the run;
the returned dict marks the data_quality accordingly.
"""
from __future__ import annotations

import logging

import numpy as np
import pandas as pd
import yfinance as yf

import config

log = logging.getLogger(__name__)


# --------------------------------------------------------------------------- #
# Daily fetch (Nifty 50 / Bank Nifty / VIX)
# --------------------------------------------------------------------------- #
def get_index_data(symbol: str, period: str = config.DAILY_PERIOD) -> pd.DataFrame:
    """Fetch OHLCV for a single index ticker. Returns columns: date, open, high, low, close, volume.

    Uses ``yf.Ticker(symbol).history(period=...)`` which the launcher has monkey-
    patched to a direct Yahoo chart-v8 HTTP call (avoids the rate-limited bulk
    endpoint).
    """
    t = yf.Ticker(symbol)
    hist = t.history(period=period, auto_adjust=False, actions=False, raise_errors=False)
    if hist is None or hist.empty:
        raise RuntimeError(f"No data returned for index ticker {symbol}")
    hist = hist.reset_index()
    hist.columns = [str(c).lower() for c in hist.columns]
    # Normalise the date column to 'date'
    for candidate in ("date",):
        if candidate in hist.columns:
            break
    else:
        for col in list(hist.columns):
            if col.lower() in ("date", "index"):
                hist = hist.rename(columns={col: "date"})
                break
    keep = [c for c in ["date", "open", "high", "low", "close", "volume"] if c in hist.columns]
    if len(keep) < 5:
        raise RuntimeError(f"Index {symbol}: missing OHLCV columns (got {list(hist.columns)})")
    return hist[keep]


# --------------------------------------------------------------------------- #
# Intraday fetch
# --------------------------------------------------------------------------- #
def get_intraday_5m(symbol: str, period: str = config.INTRADAY_PERIOD) -> pd.DataFrame:
    """Fetch 5-minute intraday OHLCV. Returns columns: Datetime, Open, High, Low, Close, Volume.

    Yahoo's intraday endpoint is per-call and rarely throttled for 2 tickers;
    the 15-min delay means the 3:20-3:25 bar is the last complete bar visible
    at 3:35 PM.
    """
    t = yf.Ticker(symbol)
    hist = t.history(period=period, interval=config.INTRADAY_INTERVAL,
                     auto_adjust=False, actions=False, raise_errors=False)
    if hist is None or hist.empty:
        return pd.DataFrame()
    hist = hist.reset_index()
    hist.columns = [str(c).lower() for c in hist.columns]
    # yfinance returns the index as 'date' for intraday; rename to 'Datetime'
    for col in list(hist.columns):
        if col.lower() in ("date", "index"):
            hist = hist.rename(columns={col: "Datetime"})
            break
    keep = [c for c in ["Datetime", "open", "high", "low", "close", "volume"] if c in hist.columns]
    if len(keep) < 5:
        return pd.DataFrame()
    return hist[keep]


# --------------------------------------------------------------------------- #
# Combined fetcher
# --------------------------------------------------------------------------- #
def get_all_context() -> dict:
    """Fetch everything the advisor needs. Per-ticker try/except so one bad
    call does not abort the run.

    Returns: {
        "nifty": daily_df | None,
        "banknifty": daily_df | None,
        "vix": daily_df | None,
        "nifty_5m": intraday_df | None,
        "banknifty_5m": intraday_df | None,
        "data_quality": "INTRADAY" | "DAILY_FALLBACK" | "STALE"
    }
    """
    out: dict = {
        "nifty": None, "banknifty": None, "vix": None,
        "nifty_5m": None, "banknifty_5m": None,
        "data_quality": "INTRADAY",
    }

    # Daily fetches
    for key, symbol, period in [
        ("nifty", config.NIFTY50_TICKER, config.DAILY_PERIOD),
        ("banknifty", config.BANKNIFTY_TICKER, config.DAILY_PERIOD),
        ("vix", config.INDIAVIX_TICKER, config.VIX_PERIOD),
    ]:
        try:
            out[key] = get_index_data(symbol, period)
        except Exception as e:
            log.error("Daily fetch failed for %s: %s", symbol, e)
            out[key] = pd.DataFrame()

    # Intraday fetches
    for key, symbol in [
        ("nifty_5m", config.NIFTY50_TICKER),
        ("banknifty_5m", config.BANKNIFTY_TICKER),
    ]:
        try:
            out[key] = get_intraday_5m(symbol)
        except Exception as e:
            log.error("Intraday fetch failed for %s: %s", symbol, e)
            out[key] = pd.DataFrame()

    # Determine data quality
    if out["nifty_5m"] is not None and not out["nifty_5m"].empty and \
       out["banknifty_5m"] is not None and not out["banknifty_5m"].empty:
        out["data_quality"] = "INTRADAY"
    elif out["nifty"] is not None and not out["nifty"].empty and \
         out["banknifty"] is not None and not out["banknifty"].empty:
        out["data_quality"] = "DAILY_FALLBACK"
    else:
        out["data_quality"] = "STALE"

    return out


# --------------------------------------------------------------------------- #
# Synthetic data helpers (for unit tests)
# --------------------------------------------------------------------------- #
def make_synthetic_daily(start_date: pd.Timestamp, n: int, base: float = 24000.0,
                         drift: float = 30.0, vol: float = 200.0, seed: int = 42) -> pd.DataFrame:
    """Generate a synthetic daily OHLCV DataFrame for testing."""
    rng = np.random.default_rng(seed)
    dates = pd.bdate_range(start_date, periods=n)
    closes = base + np.cumsum(rng.normal(drift / n, vol / np.sqrt(n), n))
    highs = closes + rng.uniform(0, vol, n)
    lows = closes - rng.uniform(0, vol, n)
    opens = closes + rng.normal(0, vol / 4, n)
    volumes = rng.integers(100_000, 1_000_000, n)
    return pd.DataFrame({
        "date": dates, "open": opens, "high": highs, "low": lows,
        "close": closes, "volume": volumes,
    })


def make_synthetic_intraday(date_: pd.Timestamp, base: float, drift: float = 0.0,
                            vol: float = 30.0, seed: int = 1) -> pd.DataFrame:
    """Generate a synthetic 5-min intraday DF for one session: 9:15-15:30 IST.

    Returns columns: Datetime, open, high, low, close, volume.
    """
    rng = np.random.default_rng(seed)
    # 5-min bars: 9:15, 9:20, ..., 15:25 (75 bars) + 15:30 (partial, dropped later)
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


if __name__ == "__main__":
    print("data module OK")

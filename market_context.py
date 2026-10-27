"""Market context: indicators + signals for Nifty / Bank Nifty at 3:20 PM.

Indicator functions (add_ema, add_rsi, add_atr, add_adx) are copied verbatim
from ``nse_screener/indicators.py`` so this project stays standalone. The
screener can change without breaking the advisor.

``IndexContext`` and ``MarketContext`` are the dataclasses that the strategy
engine consumes. The functions at the bottom turn raw OHLCV + intraday data
into those contexts.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Literal

import numpy as np
import pandas as pd

import config


# --------------------------------------------------------------------------- #
# Indicator functions (copied from nse_screener/indicators.py)
# --------------------------------------------------------------------------- #
def add_ema(df: pd.DataFrame, span: int, col: str = "close", name: str | None = None) -> pd.DataFrame:
    name = name or f"ema_{span}"
    df[name] = df[col].ewm(span=span, adjust=False).mean()
    return df


def add_rsi(df: pd.DataFrame, period: int = 14, col: str = "close", name: str | None = None) -> pd.DataFrame:
    name = name or f"rsi_{period}"
    delta = df[col].diff()
    gain = delta.clip(lower=0.0)
    loss = -delta.clip(upper=0.0)
    avg_gain = gain.ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean()
    avg_loss = loss.ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean()
    rs = avg_gain / avg_loss.replace(0.0, np.nan)
    rsi = 100.0 - (100.0 / (1.0 + rs))
    rsi = rsi.fillna(100.0)
    df[name] = rsi
    return df


def add_atr(df: pd.DataFrame, period: int = 14, name: str | None = None) -> pd.DataFrame:
    name = name or f"atr_{period}"
    high, low, close = df["high"], df["low"], df["close"]
    prev_close = close.shift(1)
    tr = pd.concat(
        [high - low, (high - prev_close).abs(), (low - prev_close).abs()], axis=1
    ).max(axis=1)
    atr = tr.ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean()
    df[name] = atr
    df["atr_pct"] = atr / close * 100.0
    return df


def add_adx(df: pd.DataFrame, period: int = 14) -> pd.DataFrame:
    high, low, close = df["high"], df["low"], df["close"]
    prev_close = close.shift(1)
    prev_high = high.shift(1)
    prev_low = low.shift(1)
    up_move = high - prev_high
    down_move = prev_low - low
    plus_dm = np.where((up_move > down_move) & (up_move > 0), up_move, 0.0)
    minus_dm = np.where((down_move > up_move) & (down_move > 0), down_move, 0.0)
    tr = pd.concat(
        [high - low, (high - prev_close).abs(), (low - prev_close).abs()], axis=1
    ).max(axis=1)
    atr = tr.ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean()
    plus_di = 100.0 * pd.Series(plus_dm, index=df.index).ewm(
        alpha=1.0 / period, adjust=False, min_periods=period
    ).mean() / atr.replace(0.0, np.nan)
    minus_di = 100.0 * pd.Series(minus_dm, index=df.index).ewm(
        alpha=1.0 / period, adjust=False, min_periods=period
    ).mean() / atr.replace(0.0, np.nan)
    di_sum = (plus_di + minus_di).replace(0.0, np.nan)
    dx = 100.0 * (plus_di - minus_di).abs() / di_sum
    dx = dx.fillna(0.0)
    adx = dx.ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean()
    df[f"plus_di_{period}"] = plus_di
    df[f"minus_di_{period}"] = minus_di
    df[f"adx_{period}"] = adx
    return df


def add_swing_low(df: pd.DataFrame, window: int = 20, name: str = "swing_low_20") -> pd.DataFrame:
    df[name] = df["low"].rolling(window=window, min_periods=1).min()
    return df


# --------------------------------------------------------------------------- #
# Dataclasses
# --------------------------------------------------------------------------- #
Trend = Literal["UP", "DOWN", "FLAT"]
Candle = Literal["BULL", "BEAR", "DOJI"]
VIXState = Literal["LOW", "NORMAL", "CAUTION", "HIGH"]
DataQuality = Literal["INTRADAY", "DAILY_FALLBACK", "STALE"]


@dataclass
class IndexContext:
    symbol: str
    spot: float                # 3:20 PM proxy close (last full 5-min bar)
    spot_open: float           # today's 9:15 IST open (from intraday if available)
    spot_prev_close: float     # yesterday's daily close
    change_pct: float
    ema_20: float
    ema_50: float
    ema_200: float
    rsi_14: float
    rsi_2: float
    atr_14: float
    atr_pct: float
    adx_14: float
    plus_di: float
    minus_di: float
    daily_trend: Trend
    intraday_trend: Trend
    candle_type: Candle
    range_pct_of_atr: float
    is_expiry_day: bool
    bars_used: int = 0         # how many 5m bars fed the snapshot
    data_quality: DataQuality = "INTRADAY"


@dataclass
class MarketContext:
    nifty: IndexContext
    banknifty: IndexContext
    vix: float
    vix_state: VIXState
    data_quality: DataQuality
    asof: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def round_to_strike(spot: float, step: int) -> int:
    """Round spot to the nearest valid strike using HALF-UP (away from zero on .5).

    Nifty step=50, BankNifty step=100. Half-up is the natural human expectation:
    24525 -> 24550, 24575 -> 24600. Python's built-in round uses banker's
    rounding (24525 -> 24500, 24625 -> 24600) which is wrong for strikes.
    """
    from math import floor
    return int(floor(spot / step + 0.5) * step)


def is_expiry_day(today: date, index: Literal["NIFTY", "BANKNIFTY"]) -> bool:
    """Bank Nifty expires Wednesday (weekday==2); Nifty expires Thursday (weekday==3)."""
    target = 2 if index == "BANKNIFTY" else 3
    return today.weekday() == target


def next_weekly_expiry(today: date, index: Literal["NIFTY", "BANKNIFTY"]) -> date:
    target = 2 if index == "BANKNIFTY" else 3
    days_ahead = (target - today.weekday()) % 7
    if days_ahead == 0:
        return today
    return today + timedelta(days=days_ahead)


def _vix_state(vix: float) -> VIXState:
    if vix < config.VIX_LOW:
        return "LOW"
    if vix < config.VIX_MID:
        return "NORMAL"
    if vix < config.VIX_HIGH:
        return "CAUTION"
    return "HIGH"


def _classify_daily_trend(spot: float, ema_50: float, ema_200: float) -> Trend:
    if spot > ema_50 > ema_200:
        return "UP"
    if spot < ema_50 < ema_200:
        return "DOWN"
    return "FLAT"


def _classify_intraday_trend(spot: float, today_open: float) -> Trend:
    if today_open <= 0:
        return "FLAT"
    diff_pct = (spot - today_open) / today_open * 100.0
    if diff_pct > 0.1:
        return "UP"
    if diff_pct < -0.1:
        return "DOWN"
    return "FLAT"


def _classify_candle(close: float, open_: float, atr: float) -> Candle:
    if atr <= 0:
        return "DOJI"
    body_ratio = (close - open_) / atr
    if body_ratio > 0.3:
        return "BULL"
    if body_ratio < -0.3:
        return "BEAR"
    return "DOJI"


# --------------------------------------------------------------------------- #
# Build context from raw data
# --------------------------------------------------------------------------- #
def _last_full_5m_bar(intraday_df: pd.DataFrame) -> tuple[pd.Series | None, pd.DataFrame | None]:
    """Return the last COMPLETED 5-min bar AND today's full session with a
    'time' column attached so the caller can filter again.

    The partial 3:25-3:30 bar is dropped because it is still forming at fetch
    time (3:35 PM after Yahoo's ~15-min delay). Today's session has 'time'
    column attached.
    """
    if intraday_df is None or intraday_df.empty:
        return None, None
    df = intraday_df.copy()
    if "Datetime" in df.columns:
        df["Datetime"] = pd.to_datetime(df["Datetime"])
    elif "date" in df.columns:
        df["Datetime"] = pd.to_datetime(df["date"])
    else:
        return None, None
    df["date"] = df["Datetime"].dt.date
    df["time"] = df["Datetime"].dt.time
    last_date = df["date"].max()
    session = df[df["date"] == last_date].reset_index(drop=True)
    if session.empty:
        return None, None
    # Keep bars strictly before 15:25 (the 3:20-3:25 bar). 3:25-3:30 is partial.
    cutoff = pd.Timestamp("15:25").time()
    closed_bars = session[session["time"] < cutoff]
    if closed_bars.empty:
        return None, session
    return closed_bars.iloc[-1], session


def _today_intraday_session(intraday_df: pd.DataFrame) -> pd.DataFrame:
    """Return only today's session (last calendar day in the DF) with 'time' col."""
    if intraday_df is None or intraday_df.empty:
        return pd.DataFrame()
    _, session = _last_full_5m_bar(intraday_df)
    return session if session is not None else pd.DataFrame()


def build_index_context(
    daily_df: pd.DataFrame,
    intraday_df: pd.DataFrame,
    strike_step: int,
    is_expiry: bool,
    symbol: str,
) -> IndexContext:
    """Build an IndexContext from a daily OHLCV DF and a 5-min intraday DF.

    ``daily_df`` must have columns: date, open, high, low, close, volume.
    ``intraday_df`` must have columns: Datetime (or date), open, high, low, close.
    """
    if daily_df is None or daily_df.empty:
        raise ValueError(f"daily_df is empty for {symbol}")

    df = daily_df.copy()
    if "date" in df.columns:
        df = df.sort_values("date").reset_index(drop=True)
    df = add_ema(df, 20)
    df = add_ema(df, 50)
    df = add_ema(df, 200)
    df = add_rsi(df, 14)
    df = add_rsi(df, 2)
    df = add_atr(df, 14)
    df = add_adx(df, 14)

    latest = df.iloc[-1]
    prev = df.iloc[-2] if len(df) >= 2 else latest
    spot_prev_close = float(prev["close"])

    # Prefer intraday 3:20 close; fall back to latest daily close.
    data_quality: DataQuality = "INTRADAY"
    last_5m, session = _last_full_5m_bar(intraday_df)
    if last_5m is not None and session is not None and not session.empty:
        spot = float(last_5m["close"])
        spot_open = float(session.iloc[0]["open"])
        bars_used = len(session[session["time"] < pd.Timestamp("15:25").time()])
    else:
        data_quality = "DAILY_FALLBACK"
        spot = float(latest["close"])
        spot_open = float(latest["open"])
        bars_used = 0

    change_pct = (spot - spot_prev_close) / spot_prev_close * 100.0 if spot_prev_close else 0.0

    candle = _classify_candle(float(last_5m["close"]) if last_5m is not None else spot,
                              float(last_5m["open"]) if last_5m is not None else spot_open,
                              float(latest["atr_14"]))

    today_high = float(session["high"].max()) if session is not None and not session.empty and "high" in session.columns else spot
    today_low = float(session["low"].min()) if session is not None and not session.empty and "low" in session.columns else spot
    atr_v = float(latest["atr_14"])
    range_pct_of_atr = (today_high - today_low) / atr_v if atr_v > 0 else 0.0

    return IndexContext(
        symbol=symbol,
        spot=round(spot, 2),
        spot_open=round(spot_open, 2),
        spot_prev_close=round(spot_prev_close, 2),
        change_pct=round(change_pct, 2),
        ema_20=round(float(latest["ema_20"]), 2),
        ema_50=round(float(latest["ema_50"]), 2),
        ema_200=round(float(latest["ema_200"]), 2),
        rsi_14=round(float(latest["rsi_14"]), 2),
        rsi_2=round(float(latest["rsi_2"]), 2),
        atr_14=round(atr_v, 2),
        atr_pct=round(float(latest["atr_pct"]), 2),
        adx_14=round(float(latest["adx_14"]), 2),
        plus_di=round(float(latest["plus_di_14"]), 2),
        minus_di=round(float(latest["minus_di_14"]), 2),
        daily_trend=_classify_daily_trend(spot, float(latest["ema_50"]), float(latest["ema_200"])),
        intraday_trend=_classify_intraday_trend(spot, spot_open),
        candle_type=candle,
        range_pct_of_atr=round(range_pct_of_atr, 2),
        is_expiry_day=is_expiry,
        bars_used=int(bars_used),
        data_quality=data_quality,
    )


def build_market_context(raw: dict) -> MarketContext:
    """Assemble MarketContext from the dict returned by ``data.get_all_context``.

    Required keys: nifty (daily DF), banknifty (daily DF), vix (daily DF),
    nifty_5m, banknifty_5m, data_quality.
    """
    nifty_daily = raw["nifty"]
    bn_daily = raw["banknifty"]
    vix_df = raw["vix"]

    if vix_df is None or vix_df.empty:
        raise ValueError("VIX daily data missing; cannot build market context")
    vix_latest = float(vix_df.sort_values("date").iloc[-1]["close"])

    today = datetime.now().date()
    nifty_ctx = build_index_context(
        nifty_daily, raw.get("nifty_5m"),
        config.NIFTY_STRIKE_STEP, is_expiry_day(today, "NIFTY"), config.NIFTY50_TICKER,
    )
    bn_ctx = build_index_context(
        bn_daily, raw.get("banknifty_5m"),
        config.BANKNIFTY_STRIKE_STEP, is_expiry_day(today, "BANKNIFTY"), config.BANKNIFTY_TICKER,
    )

    return MarketContext(
        nifty=nifty_ctx,
        banknifty=bn_ctx,
        vix=round(vix_latest, 2),
        vix_state=_vix_state(vix_latest),
        data_quality=raw.get("data_quality", "INTRADAY"),
    )


if __name__ == "__main__":
    print("market_context module OK")

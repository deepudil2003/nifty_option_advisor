"""Centralised configuration for the Nifty / Bank Nifty option-strategy advisor.

Premium assumptions are documented here because the v1 estimator is a
documented heuristic (Black-Scholes-lite), not a live option chain quote.
The disclaimer at the bottom of every report makes this explicit.
"""
from __future__ import annotations

from pathlib import Path

# --------------------------------------------------------------------------- #
# Paths
# --------------------------------------------------------------------------- #
PROJECT_ROOT: Path = Path(__file__).resolve().parent
DATA_DIR: Path = PROJECT_ROOT / "data"
LOG_DIR: Path = PROJECT_ROOT / "logs"
OUTPUT_DIR: Path = PROJECT_ROOT / "output"
TESTS_DIR: Path = PROJECT_ROOT / "tests"

DATA_DIR.mkdir(parents=True, exist_ok=True)
LOG_DIR.mkdir(parents=True, exist_ok=True)
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

LOG_FILE: Path = LOG_DIR / "advisor.log"

# --------------------------------------------------------------------------- #
# Index tickers (Yahoo Finance format)
# --------------------------------------------------------------------------- #
NIFTY50_TICKER: str = "^NSEI"
BANKNIFTY_TICKER: str = "^NSEBANK"
INDIAVIX_TICKER: str = "^INDIAVIX"

# --------------------------------------------------------------------------- #
# Data fetching
# --------------------------------------------------------------------------- #
DAILY_PERIOD: str = "2y"          # ~500 trading days; covers EMA(200) + weekly 200-WDMA
VIX_PERIOD: str = "6mo"
INTRADAY_PERIOD: str = "5d"
INTRADAY_INTERVAL: str = "5m"

# --------------------------------------------------------------------------- #
# Strike steps (NSE lot)
# --------------------------------------------------------------------------- #
NIFTY_STRIKE_STEP: int = 50
BANKNIFTY_STRIKE_STEP: int = 100

# Nov/Dec 2026 contracts: NSE circular NSE/FAOP/70616 (03-Oct-2025), effective
# 28-Oct-2025 - NIFTY 75 -> 65, BANKNIFTY 35 -> 30.
NIFTY_LOT_SIZE: int = 65
BANKNIFTY_LOT_SIZE: int = 30

# --------------------------------------------------------------------------- #
# Regime thresholds
# --------------------------------------------------------------------------- #
VIX_LOW: float = 13.0
VIX_MID: float = 16.0
VIX_HIGH: float = 20.0

ADX_TREND: float = 25.0
ADX_RANGE: float = 20.0

ATR_PCT_LOW: float = 0.6    # 0.6% of spot/day
ATR_PCT_HIGH: float = 1.5   # > 1.5% considered "high vol"

# --------------------------------------------------------------------------- #
# Premium heuristic (documented assumption — NOT a live option-chain quote)
# --------------------------------------------------------------------------- #
# A Black-Scholes-lite placeholder used to estimate the entry premium so the
# report has concrete numbers. Real trading must verify strikes and premiums
# on the broker terminal.
#
# Base ATM weekly premium = ATM_WEEKLY_PCT * spot * sqrt(dte / 7).
# Moneyness decay per strike-step is captured by OTM_PREMIUM_FACTORS.
# Both indices tested with 0.40% and slope 0.55/0.30/0.12 — produces
# realistic-looking spreads (long-short premium gap is roughly 1/3 of the
# spread width for a 1-step debit spread).
ATM_WEEKLY_PREMIUM_PCT: float = 0.0040    # 0.40% of spot for an ATM weekly option
ATM_MONTHLY_PREMIUM_PCT: float = 0.0080   # 0.80% of spot for an ATM monthly option
OTM_PREMIUM_FACTORS: dict[int, float] = {
    0: 1.00,   # ATM
    1: 0.55,   # 1 strike OTM
    2: 0.30,
    3: 0.12,
}
MIN_PREMIUM: float = 0.50  # floor in rupees
TICK_SIZE: float = 0.05    # NSE option tick

# --------------------------------------------------------------------------- #
# Strategy / output
# --------------------------------------------------------------------------- #
ADVISOR_VERSION: str = "0.1.0"
ADVISOR_NAME: str = "Nifty / Bank Nifty Option Strategy Advisor"

# Default strike widths for spreads (in steps of the index)
SPREAD_WIDTH_STEPS: int = 1
WING_WIDTH_STEPS: int = 3  # for iron condor / iron fly long wings

# --------------------------------------------------------------------------- #
# Disclaimer (printed in every report)
# --------------------------------------------------------------------------- #
DISCLAIMER: str = (
    "EDUCATIONAL USE ONLY. NOT INVESTMENT ADVICE. NOT SEBI-REGISTERED RESEARCH.\n"
    "Premiums in this report are ESTIMATES from a documented heuristic, NOT live "
    "option-chain quotes. Strike selection is ATM-based and does not consider "
    "open interest, IV skew, or liquidity. Always verify strikes and premiums on "
    "your broker terminal before placing any order. Trading involves risk of "
    "substantial loss. Past performance does not guarantee future results."
)

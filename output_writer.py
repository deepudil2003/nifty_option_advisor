"""Write the daily advisor report: human-readable text + machine-readable JSON."""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path

import config
from market_context import IndexContext, MarketContext
from strategy_engine import TradePlan


SCHEMA_VERSION = "1.0"


@dataclass
class AdvisorReport:
    run_timestamp: str
    data_source: str
    nifty_plan: TradePlan
    banknifty_plan: TradePlan
    market_context: MarketContext
    disclaimer: str


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def _fmt_money(x: float) -> str:
    if x == float("inf"):
        return "unlimited"
    return f"Rs {x:,.2f}"


def _fmt_idx(idx: IndexContext) -> str:
    return (
        f"Symbol: {idx.symbol}  Spot: {idx.spot:,.2f}  "
        f"Chg: {idx.change_pct:+.2f}%  "
        f"EMA20/50/200: {idx.ema_20:,.0f}/{idx.ema_50:,.0f}/{idx.ema_200:,.0f}  "
        f"RSI14: {idx.rsi_14:.1f}  ADX: {idx.adx_14:.1f}  ATR%: {idx.atr_pct:.2f}  "
        f"Trend(d/intra): {idx.daily_trend}/{idx.intraday_trend}  "
        f"Candle: {idx.candle_type}  Expiry: {idx.is_expiry_day}  "
        f"Data: {idx.data_quality} ({idx.bars_used} bars)"
    )


def _fmt_legs(plan: TradePlan) -> str:
    rows = []
    for leg in plan.legs:
        rows.append(
            f"  {leg.action:<4} {leg.option_type} {leg.strike:>6}  "
            f"~Rs {leg.premium_est:>7.2f}   ({leg.role})"
        )
    return "\n".join(rows)


def _fmt_plan(plan: TradePlan) -> str:
    lines = [
        f"  Strategy:   {plan.name}  ({plan.direction})",
        f"  Rationale:  {plan.rationale}",
        f"  Expiry:     {plan.expiry_note}",
        f"  Lot size:   {plan.lot_size}",
        "",
        f"  Legs:",
        _fmt_legs(plan),
        "",
        f"  Net:        {'Debit' if plan.net_debit_or_credit > 0 else 'Credit'} "
        f"Rs {abs(plan.net_debit_or_credit):.2f}/share  "
        f"(Rs {abs(plan.entry_total):,.2f} per lot)",
        f"  Max profit: {_fmt_money(plan.max_profit)}/share",
        f"  Max loss:   {plan.max_loss:.2f}/share  (Rs {plan.max_loss * plan.lot_size:,.2f} per lot)",
        f"  Capital:    ~Rs {plan.capital_required:,.2f} per lot (approx, no brokerage)",
        f"  SL:         Rs {plan.stop_loss_premium:.2f} per share",
        f"  Target:     Rs {plan.target_premium:.2f} per share",
        f"  Risk:Reward {plan.risk_reward:.2f}",
    ]
    return "\n".join(lines)


def _tomorrows_watch(ctx: MarketContext) -> list[str]:
    """Return textual watch points for tomorrow's session."""
    notes = []
    if ctx.vix_state == "HIGH":
        notes.append(f"VIX {ctx.vix:.1f} is HIGH — option premiums are inflated; "
                     "consider wider wings or reduced size.")
    elif ctx.vix_state == "LOW":
        notes.append(f"VIX {ctx.vix:.1f} is LOW — premiums are cheap; debit spreads are attractive.")
    if ctx.nifty.data_quality != "INTRADAY":
        notes.append("Nifty intraday data unavailable — recommendation based on daily close only. Verify on broker terminal.")
    if ctx.banknifty.data_quality != "INTRADAY":
        notes.append("Bank Nifty intraday data unavailable — recommendation based on daily close only.")
    if ctx.nifty.is_expiry_day:
        notes.append("NIFTY weekly expiry today — high theta; long option plays risky past 12:30 PM.")
    if ctx.banknifty.is_expiry_day:
        notes.append("BANK NIFTY weekly expiry today — high theta; long option plays risky past 12:30 PM.")
    if ctx.nifty.adx_14 < config.ADX_RANGE:
        notes.append(f"Nifty ADX {ctx.nifty.adx_14:.1f} suggests ranging market — directional bias weak.")
    if ctx.nifty.atr_pct > config.ATR_PCT_HIGH:
        notes.append(f"Nifty ATR% {ctx.nifty.atr_pct:.2f} is elevated — expect bigger swings; widen strikes if unsure.")
    return notes


# --------------------------------------------------------------------------- #
# Text report
# --------------------------------------------------------------------------- #
def write_text_report(report: AdvisorReport) -> Path:
    config.OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    today = datetime.now().date().isoformat()
    path = config.OUTPUT_DIR / f"option_advisor_{today}_report.txt"

    sep = "=" * 78
    lines: list[str] = []
    lines.append(sep)
    lines.append(f"  {config.ADVISOR_NAME}  v{config.ADVISOR_VERSION}")
    lines.append(f"  Run: {report.run_timestamp}   Data: {report.data_source}")
    lines.append(sep)
    lines.append("")
    lines.append("MARKET SNAPSHOT")
    lines.append("-" * 78)
    lines.append(f"  NIFTY:    {_fmt_idx(report.market_context.nifty)}")
    lines.append(f"  BANKNIFTY:{_fmt_idx(report.market_context.banknifty)}")
    lines.append(f"  INDIAVIX: {report.market_context.vix:.2f}  ({report.market_context.vix_state})")
    lines.append("")
    lines.append("RECOMMENDATIONS FOR NEXT TRADING DAY")
    lines.append("-" * 78)
    lines.append("")
    lines.append("[ NIFTY 50 ]")
    lines.append(_fmt_plan(report.nifty_plan))
    lines.append("")
    lines.append("[ BANK NIFTY ]")
    lines.append(_fmt_plan(report.banknifty_plan))
    lines.append("")
    lines.append("TOMORROW'S WATCH POINTS")
    lines.append("-" * 78)
    notes = _tomorrows_watch(report.market_context)
    if not notes:
        lines.append("  (no special warnings)")
    for n in notes:
        lines.append(f"  - {n}")
    lines.append("")
    lines.append("DISCLAIMER")
    lines.append("-" * 78)
    for chunk in report.disclaimer.split("\n"):
        lines.append(f"  {chunk}")
    lines.append("")
    lines.append(sep)
    lines.append("")

    path.write_text("\n".join(lines), encoding="utf-8")
    return path


# --------------------------------------------------------------------------- #
# JSON report
# --------------------------------------------------------------------------- #
def _plan_to_dict(plan: TradePlan) -> dict:
    return {
        "name": plan.name,
        "direction": plan.direction,
        "rationale": plan.rationale,
        "expiry_note": plan.expiry_note,
        "lot_size": plan.lot_size,
        "strike_step": plan.strike_step,
        "legs": [
            {
                "action": leg.action,
                "option_type": leg.option_type,
                "strike": leg.strike,
                "premium_est": leg.premium_est,
                "role": leg.role,
            }
            for leg in plan.legs
        ],
        "net_debit_or_credit": plan.net_debit_or_credit,
        "max_profit": None if plan.max_profit == float("inf") else plan.max_profit,
        "max_loss": plan.max_loss,
        "entry_total": plan.entry_total,
        "stop_loss_premium": plan.stop_loss_premium,
        "target_premium": plan.target_premium,
        "risk_reward": plan.risk_reward,
        "capital_required": plan.capital_required,
    }


def _ctx_to_dict(idx: IndexContext) -> dict:
    d = asdict(idx)
    return d


def write_json_report(report: AdvisorReport) -> Path:
    config.OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    today = datetime.now().date().isoformat()
    path = config.OUTPUT_DIR / f"option_advisor_{today}_report.json"

    out = {
        "schema_version": SCHEMA_VERSION,
        "advisor_version": config.ADVISOR_VERSION,
        "run_timestamp": report.run_timestamp,
        "data_source": report.data_source,
        "market_context": {
            "asof": report.market_context.asof,
            "data_quality": report.market_context.data_quality,
            "vix": report.market_context.vix,
            "vix_state": report.market_context.vix_state,
            "nifty": _ctx_to_dict(report.market_context.nifty),
            "banknifty": _ctx_to_dict(report.market_context.banknifty),
        },
        "nifty": {
            "context": _ctx_to_dict(report.market_context.nifty),
            "plan": _plan_to_dict(report.nifty_plan),
        },
        "banknifty": {
            "context": _ctx_to_dict(report.market_context.banknifty),
            "plan": _plan_to_dict(report.banknifty_plan),
        },
        "disclaimer": report.disclaimer,
    }
    path.write_text(json.dumps(out, indent=2, default=str), encoding="utf-8")
    return path


def write_run_summary(stats: dict) -> Path:
    config.OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    today = datetime.now().date().isoformat()
    path = config.OUTPUT_DIR / f"run_summary_{today}.json"
    path.write_text(json.dumps(stats, indent=2, default=str), encoding="utf-8")
    return path

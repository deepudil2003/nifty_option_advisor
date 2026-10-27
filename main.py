"""Nifty / Bank Nifty option strategy advisor — CLI orchestrator.

Usage:
    python main.py                          # full run, writes text + JSON report
    python main.py --preview                # also print the report to stdout
    python main.py --install-scheduler      # install Windows Task Scheduler entry
    python main.py --uninstall-scheduler    # remove the scheduled task

Output:
    output\\option_advisor_YYYY-MM-DD_report.txt
    output\\option_advisor_YYYY-MM-DD_report.json
    output\\run_summary_YYYY-MM-DD.json
    logs\\advisor.log
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from datetime import datetime
from logging.handlers import RotatingFileHandler

import config
import data
import holidays
import market_context
import output_writer
import scheduler_install
import strategy_engine


# --------------------------------------------------------------------------- #
# Logging
# --------------------------------------------------------------------------- #
def configure_logging() -> None:
    config.LOG_DIR.mkdir(parents=True, exist_ok=True)
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    for h in list(root.handlers):
        root.removeHandler(h)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s — %(message)s")
    fh = RotatingFileHandler(config.LOG_FILE, maxBytes=5_000_000, backupCount=3, encoding="utf-8")
    fh.setFormatter(fmt)
    root.addHandler(fh)
    sh = logging.StreamHandler(sys.stdout)
    sh.setFormatter(fmt)
    root.addHandler(sh)


# --------------------------------------------------------------------------- #
# Pipeline
# --------------------------------------------------------------------------- #
def run_pipeline() -> tuple[int, "Path | None"]:
    log = logging.getLogger("main")
    today = datetime.now().date()
    start = time.time()
    log.info("=== %s starting (v%s) ===", config.ADVISOR_NAME, config.ADVISOR_VERSION)

    if not holidays.is_trading_day(today):
        log.info("%s is not an NSE trading day — exiting.", today)
        return 0, None

    try:
        raw = data.get_all_context()
    except Exception as e:
        log.exception("Data fetch failed: %s", e)
        return 2, None

    if raw.get("nifty") is None or raw.get("nifty").empty or \
       raw.get("banknifty") is None or raw.get("banknifty").empty:
        log.error("Could not fetch Nifty/Bank Nifty data; aborting.")
        return 2, None

    log.info("Data quality: %s", raw.get("data_quality"))

    try:
        ctx = market_context.build_market_context(raw)
    except Exception as e:
        log.exception("Market context build failed: %s", e)
        return 3, None

    log.info("VIX: %.2f (%s); Nifty spot %.2f; BankNifty spot %.2f",
             ctx.vix, ctx.vix_state, ctx.nifty.spot, ctx.banknifty.spot)

    expiry_n = market_context.next_weekly_expiry(today, "NIFTY")
    expiry_b = market_context.next_weekly_expiry(today, "BANKNIFTY")
    dte_n = max((expiry_n - today).days, 1)
    dte_b = max((expiry_b - today).days, 1)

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

    report = output_writer.AdvisorReport(
        run_timestamp=datetime.now().isoformat(timespec="seconds"),
        data_source=raw["data_quality"].lower().replace("_", " "),
        nifty_plan=nifty_plan,
        banknifty_plan=bn_plan,
        market_context=ctx,
        disclaimer=config.DISCLAIMER,
    )

    txt_path = output_writer.write_text_report(report)
    json_path = output_writer.write_json_report(report)
    log.info("Wrote %s and %s", txt_path, json_path)

    duration = round(time.time() - start, 2)
    output_writer.write_run_summary({
        "date": today.isoformat(),
        "data_source": report.data_source,
        "vix": ctx.vix,
        "vix_state": ctx.vix_state,
        "nifty_strategy": nifty_plan.name,
        "nifty_direction": nifty_plan.direction,
        "banknifty_strategy": bn_plan.name,
        "banknifty_direction": bn_plan.direction,
        "duration_seconds": duration,
    })
    log.info("=== Done in %.1fs ===", duration)
    return 0, txt_path


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Nifty / Bank Nifty option strategy advisor (3:20 PM snapshot)"
    )
    parser.add_argument("--preview", action="store_true", help="Print the report to stdout")
    parser.add_argument("--install-scheduler", action="store_true", help="Install Windows Task Scheduler entry and exit")
    parser.add_argument("--uninstall-scheduler", action="store_true", help="Uninstall Windows Task Scheduler entry and exit")
    args = parser.parse_args(argv)

    if args.install_scheduler:
        try:
            scheduler_install.install_task()
        except Exception as e:
            print(f"ERROR installing task: {e}", file=sys.stderr)
            return 1
        return 0

    if args.uninstall_scheduler:
        try:
            scheduler_install.uninstall_task()
        except Exception as e:
            print(f"ERROR removing task: {e}", file=sys.stderr)
            return 1
        return 0

    configure_logging()
    rc, txt_path = run_pipeline()

    if rc == 0 and args.preview and txt_path is not None and txt_path.exists():
        print(txt_path.read_text(encoding="utf-8"))
    return rc


if __name__ == "__main__":
    sys.exit(main())

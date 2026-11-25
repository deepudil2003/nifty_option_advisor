import os
import json
import sys
import time
import requests
from datetime import datetime, timedelta

# Reuse the live feed + reversal engine from the intraday monitor so both
# bots share one source of truth for signals and thresholds.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from oi_monitor_github import (
    FreeLiveFeedScraper,
    FreeOIReversalEngine,
    INDEX_CONFIGS,
    _esc,
    _label,
    _ist_now,
    _in_market_window,
)

LEDGER_PATH = "data/paper180_ledger.json"
TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")
# Polling interval in seconds between engine passes during market hours.
POLL_INTERVAL = int(os.getenv("POLL_INTERVAL", "60"))
# How long (seconds) the continuous loop runs before exiting.
# GitHub Free tier caps jobs at 6h; 21600 sec = 6h exact.
LOOP_SECONDS = int(os.getenv("LOOP_SECONDS", "21600"))
# One poll per GitHub Actions run (the workflow schedules frequent, short runs).
ONCE = os.getenv("ONCE", "0").strip() in ("1", "true", "yes", "on")


def send_telegram(msg):
    if not TOKEN or not CHAT_ID:
        return
    url = f"https://api.telegram.org/bot{TOKEN}/sendMessage"
    try:
        requests.post(url, data={"chat_id": CHAT_ID, "text": msg, "parse_mode": "Markdown"}, timeout=10)
    except Exception as e:
        print(f"Telegram error: {e}")


def load_ledger():
    if not os.path.exists(LEDGER_PATH):
        return {"meta": {"total_trades": 0, "net_pnl": 0.0}, "positions": [], "daily_history": []}
    with open(LEDGER_PATH, "r") as f:
        return json.load(f)


def save_ledger(data):
    with open(LEDGER_PATH, "w") as f:
        json.dump(data, f, indent=2)


def run_engine():
    ledger = load_ledger()

    # Migrate older ledger entries that predate per-index tracking.
    for pos in ledger["positions"]:
        pos.setdefault("symbol", "NIFTY")

    scraper = FreeLiveFeedScraper()
    engine = FreeOIReversalEngine()

    start_time = time.time()
    # Persisted so a new short poll never re-opens the trade the previous
    # poll already opened for the same 15-min signal.
    last_signal_keys = ledger["meta"].setdefault("last_signal_keys", {})
    for symbol in INDEX_CONFIGS:
        last_signal_keys.setdefault(symbol, None)

    # Continuous intraday loop: keep re-fetching and re-evaluating during
    # market hours so entries/exits are never delayed by the 15-min Actions cron.
    while True:
        # Never act on stale bars. Outside the session Yahoo keeps returning the
        # previous session's data, and processing it opened trades on yesterday's
        # signals (a Saturday poll once booked three phantom trades).
        if _in_market_window():
            all_data = scraper.fetch_all()
            if not all_data:
                print("Failed to fetch market data — retrying next pass.")
            else:
                _process_pass(ledger, all_data, engine, last_signal_keys)
                save_ledger(ledger)
        else:
            print("Market closed — no trade processing this pass.")

        if ONCE:
            print("ONCE mode - single pass complete.")
            break

        # Exit once the market closes or the job's time budget is exhausted.
        if not _in_market_window():
            print("Market closed — exiting engine loop.")
            break
        if time.time() - start_time >= LOOP_SECONDS:
            print("Loop time budget exhausted — exiting engine loop.")
            break

        time.sleep(POLL_INTERVAL)


def _process_pass(ledger, all_data, engine, last_signal_keys):
    spot_by_symbol = {s: d["spot"] for s, d in all_data.items()}

    # Group open positions by index so each index can hold at most one trade.
    open_by_symbol = {}
    for pos in ledger["positions"]:
        if pos["status"] == "OPEN":
            open_by_symbol.setdefault(pos["symbol"], []).append(pos)

    unrealized = 0.0

    # 1. Manage open positions per index (SL / target / MTM).
    for symbol, positions in open_by_symbol.items():
        pos = positions[0]  # one open position per index
        spot = spot_by_symbol.get(symbol)
        if spot is None:
            # Index not in this batch — keep MTM at last known price.
            unrealized += pos.get("pnl", 0.0)
            continue

        lot_size = INDEX_CONFIGS[symbol][2]
        display = INDEX_CONFIGS[symbol][1]
        pnl = 0.0
        closed = False

        if pos["type"].startswith("BULLISH"):
            if spot <= pos["sl"]:
                pnl = spot - pos["entry"]
                pos["status"] = "CLOSED_SL"
                closed = True
            elif spot >= pos["target"]:
                pnl = spot - pos["entry"]
                pos["status"] = "CLOSED_TARGET"
                closed = True
            else:
                pnl = spot - pos["entry"]
        else:
            if spot >= pos["sl"]:
                pnl = pos["entry"] - spot
                pos["status"] = "CLOSED_SL"
                closed = True
            elif spot <= pos["target"]:
                pnl = pos["entry"] - spot
                pos["status"] = "CLOSED_TARGET"
                closed = True
            else:
                pnl = pos["entry"] - spot

        pos["current_price"] = spot
        pos["pnl"] = round(pnl * lot_size, 2)

        if closed:
            pos["exit_price"] = spot
            # Stamp WHEN the exit happened. Without it the EOD report's
            # "Closed Today" filter (exit_time startswith the report date)
            # matched nothing and every summary claimed 0 closed trades.
            pos["exit_time"] = _ist_now().strftime("%Y-%m-%d %H:%M:%S")
            ledger["meta"]["net_pnl"] = round(ledger["meta"]["net_pnl"] + pos["pnl"], 2)
            msg = (
                f"📢 *PAPER180 TRADE CLOSED* 📢\n\n"
                f"Index: `{_esc(display)}`\n"
                f"Type: `{_esc(_label(pos['type']))}`\n"
                f"Exit Price: `{spot}`\n"
                f"P&L: `Rs. {pos['pnl']:+,.2f}`\n"
                f"Status: `{_esc(_label(pos['status']))}`"
            )
            send_telegram(msg)
        else:
            unrealized += pos["pnl"]

    ledger["meta"]["unrealized_pnl"] = round(unrealized, 2)

    # 2. Open a new position on any index that doesn't have one and triggers.
    for symbol, data in all_data.items():
        if symbol in open_by_symbol:
            continue

        signal = engine.evaluate(data)
        if not signal:
            continue

        # Deduplicate identical signals within the same 15-min time bucket.
        bucket = int(time.time() / 900)
        sig_key = f"{signal['type']}_{symbol}_{bucket}"
        if sig_key == last_signal_keys.get(symbol):
            continue
        last_signal_keys[symbol] = sig_key

        lot_size = INDEX_CONFIGS[symbol][2]
        display = INDEX_CONFIGS[symbol][1]
        new_pos = {
            "id": len(ledger["positions"]) + 1,
            "timestamp": data["timestamp"],
            "symbol": symbol,
            "type": signal["type"],
            "entry": signal["entry"],
            "sl": signal["sl"],
            "target": signal["target"],
            "status": "OPEN",
            "pnl": 0.0,
        }
        ledger["positions"].append(new_pos)
        ledger["meta"]["total_trades"] += 1

        msg = (
            f"🤖 *PAPER180 AUTO-TRADE ENTERED* 🤖\n\n"
            f"Index: `{_esc(display)}`\n"
            f"Direction: `{_esc(_label(signal['type']))}`\n"
            f"Entry Price: `{signal['entry']}`\n"
            f"Stop Loss: `{signal['sl']}`\n"
            f"Target: `{signal['target']}`\n"
            f"Lot Size: `{lot_size}`\n\n"
            f"💡 Managed 100% on Cloud via GitHub Actions."
        )
        send_telegram(msg)


def run_single_pass():
    """One fetch + manage + open cycle, for callers that own the polling loop.

    oi_monitor_github.py drives this every poll so open positions are checked
    intraday instead of only when this file's own loop happens to run.
    """
    ledger = load_ledger()
    for pos in ledger["positions"]:
        pos.setdefault("symbol", "NIFTY")

    scraper = FreeLiveFeedScraper()
    engine = FreeOIReversalEngine()

    all_data = scraper.fetch_all()
    if not all_data:
        print("Paper180: no market data - skipping this pass.")
        return False

    last_signal_keys = ledger["meta"].setdefault("last_signal_keys", {})
    for symbol in INDEX_CONFIGS:
        last_signal_keys.setdefault(symbol, None)

    _process_pass(ledger, all_data, engine, last_signal_keys)
    save_ledger(ledger)
    return True


if __name__ == "__main__":
    run_engine()
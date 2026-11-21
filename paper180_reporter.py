"""Paper180 end-of-day report.

Sends ONE Telegram summary per trading day, after the session has closed.
The old version was gated to 10:20-10:50 UTC (16:00 IST) but only ran *after*
the 6-hour engine loop ended at ~15:15 IST (= 09:45 UTC), so the window could
never be hit and the daily report never fired. The check is now based on IST
and on "not reported today yet", so a late or repeated poll always delivers it.
"""
import os
import json
from datetime import datetime, timedelta
import requests

try:
    from holidays import is_trading_day
except Exception:
    def is_trading_day(d):
        return d.weekday() < 5

LEDGER_PATH = os.getenv(
    "PAPER180_LEDGER",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "paper180_ledger.json"),
)
TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")


def _ist_now():
    return datetime.utcnow() + timedelta(hours=5, minutes=30)


def send_telegram(msg):
    if not TOKEN or not CHAT_ID:
        print("Telegram not configured - skipping EOD report.")
        print(msg)
        return False
    url = "https://api.telegram.org/bot%s/sendMessage" % TOKEN
    try:
        r = requests.post(url, data={"chat_id": CHAT_ID, "text": msg, "parse_mode": "Markdown"},
                          timeout=10)
        print("Telegram sent (%s)." % r.status_code)
        return r.status_code == 200
    except Exception as e:
        print("Telegram error: %s" % e)
        return False


def run_reporter():
    now = _ist_now()
    today_str = now.date().isoformat()

    # Only after the close (15:35 IST) on an NSE trading day.
    if now.weekday() >= 5 or not is_trading_day(now.date()):
        print("Not a trading day - no EOD report.")
        return
    if now.hour * 60 + now.minute < 15 * 60 + 35:
        print("Before 15:35 IST - EOD report not due yet.")
        return

    if not os.path.exists(LEDGER_PATH):
        return

    with open(LEDGER_PATH, "r") as f:
        ledger = json.load(f)

    if ledger.get("last_reported_date") == today_str:
        print("EOD report already sent today.")
        return

    total_pnl = ledger["meta"].get("net_pnl", 0.0)
    total_trades = ledger["meta"].get("total_trades", 0)
    unrealized = ledger["meta"].get("unrealized_pnl", 0.0)

    open_pos = [p for p in ledger.get("positions", []) if p.get("status") == "OPEN"]
    closed_today = [p for p in ledger.get("positions", [])
                    if str(p.get("exit_time", "")).startswith(today_str)]

    msg = (
        "\U0001f4ca *PAPER180 DAILY REPORT* (%s)\n\n"
        "Total Trades Taken: `%s`\n"
        "Active Open Positions: `%s`\n"
        "Closed Today: `%s`\n"
        "Realized P&L: `Rs. %+,.2f`\n"
        "Open MTM: `Rs. %+,.2f`\n"
        "Total P&L (Realized + MTM): `Rs. %+,.2f`\n"
    ) % (today_str, total_trades, len(open_pos), len(closed_today),
         total_pnl, unrealized, total_pnl + unrealized)

    if open_pos:
        msg += "\n*Open Positions:*\n"
        for p in open_pos:
            msg += "- %s: %s @ `%s` (MTM `Rs. %+,.2f`)\n" % (
                p.get("symbol", "NIFTY"), str(p.get("type", "")).replace("_", " "),
                p.get("entry"), p.get("pnl", 0.0))

    send_telegram(msg)

    ledger["last_reported_date"] = today_str
    with open(LEDGER_PATH, "w") as f:
        json.dump(ledger, f, indent=2)


if __name__ == "__main__":
    run_reporter()

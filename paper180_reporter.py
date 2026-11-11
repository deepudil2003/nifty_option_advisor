import os
import json
from datetime import datetime
import requests

LEDGER_PATH = "data/paper180_ledger.json"
TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")

def send_telegram(msg):
    if not TOKEN or not CHAT_ID:
        return
    url = f"https://api.telegram.org/bot{TOKEN}/sendMessage"
    try:
        requests.post(url, data={"chat_id": CHAT_ID, "text": msg, "parse_mode": "Markdown"}, timeout=10)
    except Exception as e:
        print(f"Telegram error: {e}")

def run_reporter():
    now = datetime.utcnow()
    # Check if time is roughly 16:00 IST (10:30 UTC).
    # Widen to 10:20-10:50 UTC so a delayed :47 cron run still catches the window.
    if now.hour == 10 and 20 <= now.minute <= 50:
        if not os.path.exists(LEDGER_PATH):
            return

        with open(LEDGER_PATH, "r") as f:
            ledger = json.load(f)

        today_str = now.strftime("%Y-%m-%d")

        # Check if already reported today
        if ledger.get("last_reported_date") == today_str:
            return

        total_pnl = ledger["meta"]["net_pnl"]
        total_trades = ledger["meta"]["total_trades"]
        unrealized = ledger["meta"].get("unrealized_pnl", 0.0)

        open_pos = [p for p in ledger["positions"] if p["status"] == "OPEN"]

        msg = (
            f"📊 *PAPER180 4:00 PM DAILY REPORT* ({today_str}) 📊\n\n"
            f"Total Trades Taken: `{total_trades}`\n"
            f"Active Open Positions: `{len(open_pos)}`\n"
            f"Realized P&L: `Rs. {total_pnl:+,.2f}`\n"
            f"Open MTM: `Rs. {unrealized:+,.2f}`\n"
            f"Total P&L (Realized + MTM): `Rs. {total_pnl + unrealized:+,.2f}`\n\n"
            f"🌐 View live dashboard in repo or desktop shortcut."
        )
        send_telegram(msg)

        ledger["last_reported_date"] = today_str
        with open(LEDGER_PATH, "w") as f:
            json.dump(ledger, f, indent=2)

if __name__ == "__main__":
    run_reporter()

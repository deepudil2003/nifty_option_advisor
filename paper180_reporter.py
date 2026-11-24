"""Paper180 end-of-day report.

Sends ONE Telegram summary per trading day, after the session has closed.

The gate here has now been wrong twice in the same way: it depends on a
scheduled run landing inside a narrow clock window. First it was pinned to
10:20-10:50 UTC, which the 6-hour engine loop could never reach. Then it became
"after 15:35 IST, if not sent today" - which needs one run to land in the
15:35-16:12 IST sliver. The schedule only delivers about one run a day (see the
header of .github/workflows/nifty_monitor.yml), so that sliver is routinely
missed and ``last_reported_date`` sat at 2026-11-12 for over a week.

The gate is now "the most recent session that has already closed, if the ledger
does not record it yet". A run at 16:00 IST reports the same day. A run at
08:32 IST the next morning finds yesterday's summary unsent and sends it then,
marked as late. No single cron slot has to be lucky for the report to arrive.
"""
import os
import sys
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

# 15:35 IST = the first minute the summary is due (NSE closes at 15:30).
REPORT_DUE_MINUTES = 15 * 60 + 35
# How far back to look for the last session when a stretch of holidays/weekends
# follows the most recent one.
LOOKBACK_DAYS = 10


def _ist_now():
    return datetime.utcnow() + timedelta(hours=5, minutes=30)


def send_telegram(msg):
    if not TOKEN or not CHAT_ID:
        print("Telegram not configured - skipping EOD report.")
        try:
            print(msg)
        except UnicodeEncodeError:
            # Windows consoles are cp1252 and cannot print the emoji heading.
            print(msg.encode("ascii", "replace").decode("ascii"))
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


def last_closed_session(now):
    """Most recent trading day whose 15:35 IST summary is due at ``now``.

    Today counts only once the close has passed; before that the most recent
    session is yesterday's (or the last trading day before it).
    """
    day = now.date()
    if now.hour * 60 + now.minute < REPORT_DUE_MINUTES:
        day -= timedelta(days=1)
    for _ in range(LOOKBACK_DAYS):
        if is_trading_day(day):
            return day
        day -= timedelta(days=1)
    return None


def run_reporter():
    """Send the newest session that is still unreported. True if nothing is owed."""
    now = _ist_now()
    due = last_closed_session(now)
    if due is None:
        print("No recent trading session - no EOD report.")
        return True
    due_str = due.isoformat()

    if not os.path.exists(LEDGER_PATH):
        print("No ledger at %s - no EOD report." % LEDGER_PATH)
        return True

    with open(LEDGER_PATH, "r") as f:
        ledger = json.load(f)

    last_reported = str(ledger.get("last_reported_date") or "")
    if last_reported >= due_str:
        print("EOD report for %s already sent (last_reported_date=%s)." % (due_str, last_reported))
        return True

    total_pnl = ledger["meta"].get("net_pnl", 0.0)
    total_trades = ledger["meta"].get("total_trades", 0)
    unrealized = ledger["meta"].get("unrealized_pnl", 0.0)

    open_pos = [p for p in ledger.get("positions", []) if p.get("status") == "OPEN"]
    closed_today = [p for p in ledger.get("positions", [])
                    if str(p.get("exit_time", "")).startswith(due_str)]

    # NB: build with .format(), not %: "%+,.2f" is not a valid %-format and
    # raised ValueError, so this report could never be sent at all.
    msg = (
        "\U0001f4ca *PAPER180 DAILY REPORT* ({})\n\n"
        "Total Trades Taken: `{}`\n"
        "Active Open Positions: `{}`\n"
        "Closed Today: `{}`\n"
        "Realized P&L: `Rs. {:+,.2f}`\n"
        "Open MTM: `Rs. {:+,.2f}`\n"
        "Total P&L (Realized + MTM): `Rs. {:+,.2f}`\n"
    ).format(due_str, total_trades, len(open_pos), len(closed_today),
             total_pnl, unrealized, total_pnl + unrealized)

    if open_pos:
        msg += "\n*Open Positions:*\n"
        for p in open_pos:
            msg += "- {}: {} @ `{}` (MTM `Rs. {:+,.2f}`)\n".format(
                p.get("symbol", "NIFTY"), str(p.get("type", "")).replace("_", " "),
                p.get("entry"), p.get("pnl", 0.0))

    # Say so plainly when this is a make-up report: a summary arriving the next
    # morning must not read like a fresh same-day one.
    if due != now.date():
        msg += "\n_Sent late: no run landed between 15:35 IST and midnight._\n"

    if not send_telegram(msg):
        # Leave last_reported_date untouched so the next poll retries instead of
        # dropping the day permanently.
        print("EOD report for %s NOT delivered - will retry on the next run." % due_str)
        return False

    ledger["last_reported_date"] = due_str
    with open(LEDGER_PATH, "w") as f:
        json.dump(ledger, f, indent=2)
    print("EOD report for %s sent and recorded." % due_str)
    return True


if __name__ == "__main__":
    sys.exit(0 if run_reporter() else 1)

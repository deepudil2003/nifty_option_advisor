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

The message itself is deliberately HIGH LEVEL - trades, wins/losses, win rate
and P/L - and nothing else. The old version listed every signal of the session
and every open position; on 2026-12-01 that made the message longer than
Telegram's 4096-character limit, so the whole summary was rejected and no
report arrived at all.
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


def _rs(value):
    """Rupee amount with an explicit sign: Rs. -15,199.80 / Rs. +403.25."""
    return "Rs. {:+,.2f}".format(float(value or 0.0))


def load_ledger(path=None):
    """The ledger dict, or {} when it does not exist yet (first ever run)."""
    path = path or LEDGER_PATH
    try:
        with open(path, "r") as f:
            return json.load(f)
    except Exception:
        return {}


def session_stats(ledger, session):
    """High-level numbers for one session, from the paper ledger.

    A trade counts for ``session`` when it was CLOSED on that date (exit_time),
    which is what a daily report is about. Trades still open are summarised
    separately as MTM so the report never silently mixes the two.
    """
    positions = ledger.get("positions", []) or []
    closed = [p for p in positions
              if str(p.get("exit_time", "")).startswith(str(session))]
    wins = [p for p in closed if float(p.get("pnl") or 0.0) > 0]
    losses = [p for p in closed if float(p.get("pnl") or 0.0) < 0]
    open_positions = [p for p in positions if p.get("status") == "OPEN"]

    realised = sum(float(p.get("pnl") or 0.0) for p in closed)
    unrealised = sum(float(p.get("pnl") or 0.0) for p in open_positions)
    trades = len(closed)

    return {
        "session": str(session),
        "trades": trades,
        "wins": len(wins),
        "losses": len(losses),
        "win_rate": (100.0 * len(wins) / trades) if trades else 0.0,
        "realised": realised,
        "open_positions": len(open_positions),
        "unrealised": unrealised,
        "total": realised + unrealised,
        "all_time_trades": len([p for p in positions
                                if str(p.get("status", "")).startswith("CLOSED")]),
        "all_time_net": float(ledger.get("meta", {}).get("net_pnl") or 0.0),
        "realised_all_time": float(ledger.get("meta", {}).get("net_pnl") or 0.0),
    }


def summary_message(session, ledger=None, note=""):
    """The high-level EOD message: trades, WINS/LOSS, win rate, P/L.

    Only these numbers go to Telegram - it is what the operator asked to see,
    and it keeps the message far below the 4096-character limit.
    """
    ledger = ledger if ledger is not None else load_ledger()
    stats = session_stats(ledger, session)
    lines = ["\U0001f4ca *EOD %s*" % stats["session"], ""]
    if stats["trades"] == 0:
        lines.append("Trades: `0`")
        lines.append("WINS / LOSS: `0 / 0`")
        lines.append("Win rate: `-`")
    else:
        lines.append("Trades: `%d`" % stats["trades"])
        lines.append("WINS / LOSS: `%d / %d`" % (stats["wins"], stats["losses"]))
        lines.append("Win rate: `%.1f%%`" % stats["win_rate"])
    lines.append("Realised P/L: `%s`" % _rs(stats["realised"]))
    if stats["open_positions"]:
        lines.append("Open: `%d` (MTM `%s`)" % (stats["open_positions"],
                                                _rs(stats["unrealised"])))
    lines.append("*Total P/L: %s*" % _rs(stats["total"]))
    lines.append("")
    lines.append("_All time: %d trades, %s_" % (stats["all_time_trades"],
                                                _rs(stats["all_time_net"])))
    if note:
        lines.append("")
        lines.append(note)
    return "\n".join(lines)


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

    ledger = load_ledger()
    last_reported = str(ledger.get("last_reported_date") or "")
    if last_reported >= due_str:
        print("EOD report for %s already sent (last_reported_date=%s)." % (due_str, last_reported))
        return True

    # Say so plainly when this is a make-up report: a summary arriving the next
    # morning must not read like a fresh same-day one.
    note = ""
    if due != now.date():
        note = "_Sent late: no run landed after the close on %s._" % due_str

    msg = summary_message(due_str, ledger=ledger, note=note)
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

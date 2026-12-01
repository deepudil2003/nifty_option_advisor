"""Intraday reversal monitor for NIFTY / BANK NIFTY / SENSEX / MIDCAP 50.

Designed for GitHub Actions, where scheduled triggers routinely fire HOURS
late (a 09:15 IST cron can start at 17:40 IST). The old design relied on the
trigger arriving exactly at market open and on a single 6-hour loop, so a late
start meant the job exited immediately and no signal was ever sent.

This version is a short, repeatable poll:
  * ONCE=1 (default in CI) -> fetch once, act, exit (cheap, safe to run often).
  * otherwise              -> continuous loop (local use).

Every poll:
  * during market hours -> evaluate the 4 indices, send any NEW signal, and
    send a heartbeat every HEARTBEAT_INTERVAL seconds (30 min) so Telegram is
    never silent.
  * after the close on a trading day -> send ONE end-of-day summary with the
    day's move and every signal that fired today.

State (last fired signal per index, today's signals, heartbeat time, EOD date)
is persisted in data/monitor_state.json so repeated polls never re-send the
same signal.

Testing overrides:
  ONCE=1 / ONCE=0            single pass vs continuous loop
  TEST_MODE=1                send a heartbeat immediately (manual test)
  FORCE_WINDOW=1             pretend the market is open (offline testing)
  FORCE_EOD=1                pretend the session has closed (offline testing)
"""
import json
import os
import ssl
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta

import requests

try:  # holidays.py is part of the repo; fall back to weekdays only
    from holidays import is_trading_day
except Exception:  # pragma: no cover
    def is_trading_day(d):
        return d.weekday() < 5

# Telegram config from GitHub Secrets
TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")
TEST_MODE = os.getenv("TEST_MODE", "0").strip() in ("1", "true", "yes", "on")
ONCE = os.getenv("ONCE", "0").strip() in ("1", "true", "yes", "on")
FORCE_WINDOW = os.getenv("FORCE_WINDOW", "0").strip() in ("1", "true", "yes", "on")
FORCE_EOD = os.getenv("FORCE_EOD", "0").strip() in ("1", "true", "yes", "on")

# How long (seconds) a single GitHub Actions job should keep polling
# before exiting. GitHub Free tier caps jobs at 6h; 21600 sec = 6h exact.
LOOP_SECONDS = int(os.getenv("LOOP_SECONDS", "21600"))
POLL_INTERVAL = int(os.getenv("POLL_INTERVAL", "60"))

# Rationing. The loop is the biggest Actions-minute spender in this repo: a
# session-long loop costs ~420 min/day, which is ~9,000 a month against the
# 2,000 free private-repo allowance. A run that arrives after the day already
# has this many polls on record does not start another loop (see main), so the
# daily bill stays at roughly one loop. It is a threshold rather than "> 0" on
# purpose: a loop that died after a poll or two left the day uncovered, and
# that day must stay replaceable.
RATION_MIN_POLLS = int(os.getenv("RATION_MIN_POLLS", "10"))

# Session coverage. LOOP_SECONDS is what the free private-repo allowance can
# pay for; a *cover* run is the operator explicitly asking for the whole
# session instead. It polls until 15:30 IST or SESSION_BUDGET seconds,
# whichever comes first - the budget is 5h45m so the EOD steps and the state
# commit still fit under GitHub's 6h job cap. COVER_RUNS_MAX caps how many of
# them one trading day may contain: a pinger that double-fires must not be able
# to stack two six-hour loops into one day.
COVER_SESSION = os.getenv("COVER_SESSION", "0").strip() in ("1", "true", "yes", "on")
SESSION_BUDGET = int(os.getenv("SESSION_BUDGET", str(345 * 60)))
COVER_RUNS_MAX = int(os.getenv("COVER_RUNS_MAX", "2"))
# Heartbeat interval (seconds) - how often to send a "still alive" status to
# Telegram. Default 1800s (30 min): enough to prove the monitor is running
# without spamming the chat on every short poll.
HEARTBEAT_INTERVAL = int(os.getenv("HEARTBEAT_INTERVAL", "1800"))

HERE = os.path.dirname(os.path.abspath(__file__))
STATE_PATH = os.getenv("MONITOR_STATE_PATH", os.path.join(HERE, "data", "monitor_state.json"))

# Anything that stopped an alert from reaching Telegram is collected here and
# turned into a non-zero exit code at the end of the run. Without this a bad
# token, a blocked Yahoo feed or an unreachable Telegram produced a GREEN
# GitHub Actions run with no alert - indistinguishable from "nothing fired".
FAILURES = []


def record_failure(reason):
    FAILURES.append(reason)
    print("ALERT FAILURE: %s" % reason)

# Index configurations: symbol -> (yahoo_ticker, display_name, lot_size)
# Lot sizes per the exchange circulars in force for Nov/Dec 2026 contracts:
#   NSE NSE/FAOP/70616 (03-Oct-2025, effective 28-Oct-2025):
#       NIFTY 75 -> 65, BANKNIFTY 35 -> 30, MIDCPNIFTY 140 -> 120
#   BSE: SENSEX 20 (moves to 25 for contracts expiring from January 2027)
# P&L in paper180_engine is index points x lot_size, so these must stay right.
INDEX_CONFIGS = {
    "NIFTY": ("^NSEI", "NIFTY 50", 65),
    "BANKNIFTY": ("^NSEBANK", "BANK NIFTY", 30),
    "SENSEX": ("^BSESN", "SENSEX", 20),
    "MIDCAP": ("^NSEMDCP50", "NIFTY MIDCAP 50", 120),
}


def _safe_print(text):
    """Print without crashing on consoles that cannot encode emoji (Windows)."""
    try:
        print(text)
    except UnicodeEncodeError:
        print(text.encode("ascii", "replace").decode("ascii"))


TELEGRAM_MAX_CHARS = 3800  # headroom under Telegram's hard 4096-char limit


def _split_message(text, limit=TELEGRAM_MAX_CHARS):
    """Split *text* into chunks of at most *limit* characters, on line breaks.

    Telegram rejects a single message longer than 4096 characters outright, so
    anything that can grow with the trading day (the EOD signal list) has to be
    sent in parts rather than dropped.
    """
    chunks = []
    current = ""
    for line in str(text).split("\n"):
        while len(line) > limit:          # a single line longer than a message
            if current:
                chunks.append(current)
                current = ""
            chunks.append(line[:limit])
            line = line[limit:]
        candidate = line if not current else current + "\n" + line
        if len(candidate) <= limit:
            current = candidate
        else:
            chunks.append(current)
            current = line
    if current or not chunks:
        chunks.append(current)
    return chunks


def send_telegram(msg):
    """Send a Markdown message, split over several Telegram messages when it is
    longer than the 4096-character limit. Returns True only when every part was
    accepted.

    Telegram answers HTTP 400 "Bad Request: message is too long" for a single
    message over 4096 chars and delivers nothing at all. The end-of-day summary
    lists every signal of the day, so on a busy session (70 signals on
    2026-12-01) it outgrew the limit and the summary silently never arrived.
    """
    if not TOKEN or not CHAT_ID:
        print("Telegram not configured (TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID missing).")
        _safe_print(msg)
        record_failure("TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID is not set")
        return False
    url = "https://api.telegram.org/bot%s/sendMessage" % TOKEN
    parts = _split_message(msg)
    all_ok = True
    for index, part in enumerate(parts, 1):
        suffix = "" if len(parts) == 1 else " part %d/%d" % (index, len(parts))
        try:
            r = requests.post(
                url,
                data={"chat_id": CHAT_ID, "text": part, "parse_mode": "Markdown"},
                timeout=15,
            )
            if r.status_code != 200:
                # Retry once without Markdown so a formatting quirk never
                # swallows an alert.
                print("Telegram HTTP %s: %s - retrying plain" % (r.status_code, r.text[:200]))
                r = requests.post(
                    url,
                    data={"chat_id": CHAT_ID,
                          "text": part.replace("`", "").replace("*", "")},
                    timeout=15,
                )
            _safe_print("Telegram sent (%s)%s." % (r.status_code, suffix))
            if r.status_code != 200:
                record_failure("Telegram rejected the message: HTTP %s %s" % (
                    r.status_code, r.text[:160]))
                all_ok = False
        except Exception as e:
            print("Telegram alert error: %s" % e)
            record_failure("Telegram unreachable: %s" % e)
            all_ok = False
    return all_ok


def _esc(s):
    """Escape Telegram Markdown special chars so values like BULLISH_REVERSAL
    don't get mangled (underscores are parsed as italic markers)."""
    bs = chr(92)
    return str(s).replace("*", bs + "*").replace("[", bs + "[").replace("]", bs + "]")


def _label(s):
    """Display-friendly version of a signal type/status: underscores -> spaces.
    Telegram renders escaped underscores with a visible backslash, so the
    robust fix is to simply not send underscores to Telegram at all."""
    return str(s).replace("_", " ")


def _ist_now():
    """Current time in Asia/Kolkata (UTC+5:30)."""
    return datetime.utcnow() + timedelta(hours=5, minutes=30)


def _in_market_window():
    """True between 09:00 and 15:30 IST, Mon-Fri (FORCE_WINDOW for tests)."""
    if FORCE_WINDOW:
        return True
    now = _ist_now()
    if now.weekday() >= 5 or not is_trading_day(now.date()):
        return False
    mins = now.hour * 60 + now.minute
    return 9 * 60 <= mins <= 15 * 60 + 30


def _eod_due(state, now):
    """True once per trading day, after the session has closed."""
    if FORCE_EOD:
        return state.get("eod_date") != now.date().isoformat()
    if now.weekday() >= 5 or not is_trading_day(now.date()):
        return False
    # 15:30, the close, not 15:35: the run that polled the session to its end is
    # still alive at 15:31, and waiting for a separate post-close trigger is how
    # 2026-12-01 ended with no summary at all.
    if now.hour * 60 + now.minute < 15 * 60 + 30:
        return False
    return state.get("eod_date") != now.date().isoformat()


def _seconds_until_open(now=None):
    """Seconds until 09:00 IST, or None when today's session is already over.

    A scheduled trigger routinely starts before the open. Dropping that run
    after one no-op pass is what used to waste the only trigger of the day, so
    the loop sleeps here until the session actually begins.
    """
    now = now or _ist_now()
    if now.weekday() >= 5 or not is_trading_day(now.date()):
        return None
    if now.hour * 60 + now.minute > 15 * 60 + 30:
        return None
    open_dt = now.replace(hour=9, minute=0, second=0, microsecond=0)
    if now >= open_dt:
        return 0
    return int((open_dt - now).total_seconds())


# --------------------------------------------------------------------------- #
# State (persisted so short polls never repeat themselves)
# --------------------------------------------------------------------------- #
def load_state():
    try:
        with open(STATE_PATH, "r") as f:
            return json.load(f)
    except Exception:
        return {}


def save_state(state):
    try:
        os.makedirs(os.path.dirname(STATE_PATH), exist_ok=True)
        with open(STATE_PATH, "w") as f:
            json.dump(state, f, indent=2)
    except Exception as e:
        print("Could not save state: %s" % e)


def fresh_state_if_new_day(state, today):
    if state.get("date") == today:
        return state
    return {
        "date": today,
        "last_signal": {},
        "signals_today": [],
        "last_heartbeat_ts": 0.0,
        "polls_today": 0,
        "eod_date": state.get("eod_date"),
    }


# --------------------------------------------------------------------------- #
# Data feed
# --------------------------------------------------------------------------- #
class FreeLiveFeedScraper:
    def __init__(self):
        self.ctx = ssl.create_default_context()
        self.ctx.check_hostname = False
        self.ctx.verify_mode = ssl.CERT_NONE
        self.headers = {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
        }

    def _fetch_direct(self, domain, ticker):
        quoted = urllib.parse.quote(ticker, safe="")
        url = 'https://%s/v8/finance/chart/%s?range=1d&interval=15m' % (domain, quoted)
        req = urllib.request.Request(url, headers=self.headers)
        with urllib.request.urlopen(req, context=self.ctx, timeout=12) as response:
            raw_data = response.read().decode('utf-8')
            data = json.loads(raw_data)
            result = data['chart']['result'][0]
            meta = result.get('meta', {})
            quote = result['indicators']['quote'][0]

            closes = [c for c in quote['close'] if c is not None]
            volumes = [v for v in (quote.get('volume') or []) if v is not None]

            if not closes:
                return None

            # Yahoo appends a filler bar that repeats the previous close (seen
            # outside market hours, and sometimes for the in-progress bar).
            # Left in place it makes the 15m velocity look like exactly 0 and
            # suppresses every signal, so trim repeated tail values first.
            while len(closes) >= 2 and closes[-1] == closes[-2]:
                closes.pop()

            spot = round(meta.get('regularMarketPrice') or closes[-1], 2)
            velocity_15m = round(closes[-1] - closes[-2], 2) if len(closes) >= 2 else 0.0

            volume_recent = volumes[-1] if volumes else 1000
            volume_prev = volumes[-2] if len(volumes) >= 2 else 1000
            vol_ratio = volume_recent / volume_prev if volume_prev > 0 else 1.0

            prev_close = meta.get('chartPreviousClose') or meta.get('previousClose')
            if prev_close is None and len(closes) >= 2:
                prev_close = closes[-2]

            # OI proxy: velocity * multipliers * vol_ratio
            call_oi_change = int(-velocity_15m * 15000 * vol_ratio)
            put_oi_change = int(velocity_15m * 18000 * vol_ratio)

            base_pcr = 1.0 + (velocity_15m / 80.0)
            pcr = max(0.4, min(1.8, round(base_pcr, 2)))

            return {
                "spot": spot,
                "prev_close": round(float(prev_close), 2) if prev_close else None,
                "velocity_15m": velocity_15m,
                "call_oi_change": call_oi_change,
                "put_oi_change": put_oi_change,
                "pcr": pcr,
                "timestamp": _ist_now().strftime("%H:%M:%S"),
            }

    def _fetch_yfinance(self, ticker):
        try:
            import yfinance as yf
            df = yf.download(ticker, period='5d', interval='15m', progress=False)
            if df is None or df.empty or len(df) < 2:
                return None

            close_col = df['Close']
            if hasattr(close_col, 'columns'):
                close_col = close_col.iloc[:, 0]

            closes = close_col.dropna().tolist()
            if len(closes) < 2:
                return None

            spot = round(float(closes[-1]), 2)
            velocity_15m = round(float(closes[-1] - closes[-2]), 2)

            call_oi_change = int(-velocity_15m * 15000)
            put_oi_change = int(velocity_15m * 18000)

            base_pcr = 1.0 + (velocity_15m / 80.0)
            pcr = max(0.4, min(1.8, round(base_pcr, 2)))

            return {
                "spot": spot,
                "prev_close": round(float(closes[-2]), 2),
                "velocity_15m": velocity_15m,
                "call_oi_change": call_oi_change,
                "put_oi_change": put_oi_change,
                "pcr": pcr,
                "timestamp": _ist_now().strftime("%H:%M:%S"),
            }
        except Exception as e:
            print("yfinance fallback failed for %s: %s" % (ticker, e))
            return None

    def fetch_all(self):
        """Fetch live data for all configured indices."""
        results = {}
        for symbol, (ticker, display_name, lot_size) in INDEX_CONFIGS.items():
            data = None
            # Try direct Yahoo chart API first (both domains)
            for domain in ['query1.finance.yahoo.com', 'query2.finance.yahoo.com']:
                try:
                    data = self._fetch_direct(domain, ticker)
                    if data:
                        break
                except Exception:
                    continue
            # Fallback to yfinance
            if not data:
                data = self._fetch_yfinance(ticker)
            if data:
                data["symbol"] = symbol
                data["display_name"] = display_name
                data["lot_size"] = lot_size
                results[symbol] = data
            else:
                print("No data for %s (%s)" % (display_name, ticker))
        return results


class FreeOIReversalEngine:
    def __init__(self, velocity_threshold=8.0, oi_threshold=50000):
        self.velocity_threshold = float(os.getenv("VELOCITY_THRESHOLD", str(velocity_threshold)))
        self.oi_threshold = int(os.getenv("OI_THRESHOLD", str(oi_threshold)))

    def evaluate(self, data):
        if not data:
            return None

        spot = data["spot"]
        vel = data["velocity_15m"]
        call_chg = data["call_oi_change"]
        put_chg = data["put_oi_change"]
        pcr = data["pcr"]
        symbol = data.get("symbol", "UNKNOWN")
        display_name = data.get("display_name", symbol)

        # Bullish Reversal
        if vel >= self.velocity_threshold and put_chg > self.oi_threshold and pcr >= 1.05:
            return {
                "type": "BULLISH_REVERSAL (15m)",
                "symbol": symbol,
                "display_name": display_name,
                "entry": spot,
                "sl": round(spot - 45, 2),
                "target": round(spot + 100, 2),
                "rr": round((100) / (45), 2),
                "reason": "Strong +%s pts 15m candle surge | Put OI +%s | PCR: %s" % (
                    vel, "{:,}".format(put_chg), pcr),
            }

        # Bearish Reversal
        elif vel <= -self.velocity_threshold and call_chg > self.oi_threshold and pcr <= 0.90:
            return {
                "type": "BEARISH_REVERSAL (15m)",
                "symbol": symbol,
                "display_name": display_name,
                "entry": spot,
                "sl": round(spot + 45, 2),
                "target": round(spot - 100, 2),
                "rr": round((100) / (45), 2),
                "reason": "Sharp %s pts 15m candle drop | Call OI +%s | PCR: %s" % (
                    vel, "{:,}".format(call_chg), pcr),
            }
        return None


def _status_line(symbol, data):
    """One-line status for a single index, used by the heartbeat."""
    if not data:
        return "- %s: `no data`" % _esc(INDEX_CONFIGS[symbol][1])
    vel = data["velocity_15m"]
    near = ""
    if abs(vel) >= 8.0:
        near = " near-signal"
    chg = ""
    if data.get("prev_close"):
        pct = (data["spot"] - data["prev_close"]) / data["prev_close"] * 100.0
        chg = " (%+.2f%%)" % pct
    return "- %s: `%s`%s 15m `%+g`%s" % (
        _esc(data['display_name']), data['spot'], chg, vel, near)


# --------------------------------------------------------------------------- #
# Actions for a single poll
# --------------------------------------------------------------------------- #
def _fire_signals(all_data, engine, state):
    fired = []
    for symbol, data in all_data.items():
        signal = engine.evaluate(data)
        if not signal:
            continue
        # Deduplicate identical signals within the same 15-min time bucket so a
        # poll every few minutes never re-sends the same alert.
        bucket = int(time.time() / 900)
        sig_key = "%s_%s_%s" % (signal['type'], symbol, bucket)
        if state.setdefault("last_signal", {}).get(symbol) == sig_key:
            continue
        state["last_signal"][symbol] = sig_key

        msg = (
            "\U0001f6a8 *%s 15M REVERSAL SIGNAL* \U0001f6a8\n\n"
            "Direction: `%s`\n"
            "Entry Price: `%s`\n"
            "Stop Loss: `%s`\n"
            "Target: `%s`\n"
            "Risk/Reward: `%s`\n\n"
            "\U0001f4a1 *Reason:* %s"
        ) % (
            signal['display_name'], _esc(_label(signal['type'])), signal['entry'],
            signal['sl'], signal['target'], signal['rr'], signal['reason'],
        )
        send_telegram(msg)
        print("SIGNAL FIRED: %s %s @ %s" % (
            signal['type'], signal['display_name'], signal['entry']))

        fired.append({
            "symbol": symbol,
            "name": signal["display_name"],
            "type": signal["type"],
            "entry": signal["entry"],
            "time": _ist_now().strftime("%H:%M"),
        })

    if fired:
        state.setdefault("signals_today", []).extend(fired)
    return bool(fired)


def _maybe_heartbeat(all_data, state, force=False):
    now_ts = time.time()
    if not force and now_ts - float(state.get("last_heartbeat_ts", 0)) < HEARTBEAT_INTERVAL:
        return False
    state["last_heartbeat_ts"] = now_ts
    lines = [_status_line(s, d) for s, d in all_data.items()]
    send_telegram(
        "\U0001f7e2 *Multi-Index Monitor Heartbeat*\n"
        "Time: `%s` IST\n%s\nScanning all %d indices." % (
            _ist_now().strftime('%H:%M:%S'), chr(10).join(lines), len(INDEX_CONFIGS))
    )
    return True


def _send_eod(all_data, state, now):
    lines = ["\U0001f4ca *END OF DAY SUMMARY - %s*" % now.date().isoformat(), ""]
    for symbol, data in all_data.items():
        if not data:
            lines.append("- %s: `no data`" % _esc(INDEX_CONFIGS[symbol][1]))
            continue
        if data.get("prev_close"):
            pct = (data["spot"] - data["prev_close"]) / data["prev_close"] * 100.0
            lines.append("- %s: `%s`  *%+.2f%%*" % (
                _esc(data['display_name']), data['spot'], pct))
        else:
            lines.append("- %s: `%s`" % (_esc(data['display_name']), data['spot']))
    lines.append("")

    scans = int(state.get("polls_today") or 0)
    last_poll = state.get("last_poll_ist") or "never"
    lines.append("Market-hours scans: `%d` (last: `%s` IST)" % (scans, last_poll))
    lines.append("")

    sigs = state.get("signals_today", [])
    if sigs:
        lines.append("*Signals fired today (%d):*" % len(sigs))
        for s in sigs:
            lines.append("- %s - %s at `%s` (%s IST)" % (
                _esc(s['name']), _esc(_label(s['type'])), s['entry'], s['time']))
    elif scans == 0:
        # Nothing was ever evaluated, so "no signals" would be a lie: the
        # market never got looked at. Say so and fail the run.
        lines.append("_The monitor never scanned during market hours today_")
        lines.append("_0 polls - the schedule did not run, so this is not a quiet market._")
        record_failure(
            "EOD %s: 0 in-session scans - no poll ran during market hours"
            % now.date().isoformat())
    else:
        lines.append("_No reversal signals fired in %d in-session scans._" % scans)
    lines.append("")
    lines.append("\U0001f310 Cloud monitor ran on GitHub Actions.")

    sent = send_telegram("\n".join(lines))
    # Record delivery only once Telegram accepted it. Marking the day reported
    # after a rejected send is what made a failed summary permanent: every later
    # run saw eod_date already set and stayed silent.
    if sent:
        state["eod_date"] = now.date().isoformat()
    print("End-of-day summary sent=%s" % sent)
    return sent


def _paper_pass():
    """Run one Paper180 pass so open paper positions are managed every poll.

The workflow used to run paper180_engine.py as a separate step after this
one. Now that this loop covers the session, that step only reaches the
runner after the close - so without this the managed positions would never
be checked intraday. Imported here rather than at the top because
paper180_engine imports this module.
"""
    if os.getenv("PAPER_PASS", "1").strip().lower() in ("0", "false", "no", "off"):
        return False
    try:
        import paper180_engine
        return bool(paper180_engine.run_single_pass())
    except Exception as e:
        print("Paper180 pass failed: %s" % e)
        record_failure("Paper180 pass failed: %s" % e)
        return False


def run_pass(scraper, engine, state):
    """One poll. Returns True when state changed and should be saved."""
    all_data = scraper.fetch_all()
    if not all_data:
        msg = "No market data returned (Yahoo unreachable) - skipping this pass."
        print(msg)
        # During the session this is a real outage: with no data no alert can
        # possibly fire, so fail the run instead of reporting success.
        if _in_market_window():
            record_failure(msg)
        return False

    now = _ist_now()
    changed = False
    if _in_market_window():
        # Count the scans that actually happened inside the session. The EOD
        # summary quotes this number: "no signals" after 0 scans is a broken
        # schedule, not a quiet market, and must not be reported as the latter.
        state["polls_today"] = int(state.get("polls_today") or 0) + 1
        state["last_poll_ist"] = now.strftime("%H:%M:%S")
        changed = True
        changed |= _fire_signals(all_data, engine, state)
        changed |= _paper_pass()
        # First poll of the day always announces itself, then every 30 min.
        first_of_day = not state.get("last_heartbeat_ts")
        changed |= _maybe_heartbeat(all_data, state, force=first_of_day)
    elif _eod_due(state, now):
        _send_eod(all_data, state, now)
        changed = True
    else:
        # Nothing is evaluated outside the session (Yahoo keeps serving the
        # previous session's bars, which once booked phantom trades). But one
        # proof-of-life per day proves the cron itself still fires, so an empty
        # Telegram chat always means "workflow not running", not "no signal".
        today = now.date().isoformat()
        if state.get("offhours_ping_date") != today:
            lines = [_status_line(s, d) for s, d in all_data.items()]
            if send_telegram(
                "\U0001f7e1 *Monitor alive - market closed*\n"
                "Time: `%s` IST\n%s\nNext signal scan: 09:00 IST." % (
                    now.strftime('%H:%M:%S'), chr(10).join(lines))
            ):
                state["offhours_ping_date"] = today
                changed = True
        print("Market closed (%s IST) - nothing due this pass." % now.strftime('%H:%M'))
    return changed


def main():
    scraper = FreeLiveFeedScraper()
    engine = FreeOIReversalEngine()
    state = fresh_state_if_new_day(load_state(), _ist_now().date().isoformat())

    if TEST_MODE:
        all_data = scraper.fetch_all()
        lines = [_status_line(s, d) for s, d in all_data.items()]
        send_telegram(
            "\U0001f7e2 *Multi-Index Monitor Heartbeat* (Test Mode)\n"
            "Time: `%s` IST\n%s\nStatus: Active and scanning intraday ticks." % (
                _ist_now().strftime('%H:%M:%S'), chr(10).join(lines))
        )

    start_time = time.time()
    polls_at_start = int(state.get("polls_today") or 0)
    cover_claimed = False
    while True:
        if run_pass(scraper, engine, state):
            save_state(state)

        # ONCE mode: a single poll per GitHub Actions run.
        if ONCE:
            break

        # One polling loop per trading day. Without this, every queued trigger
        # behind a finished loop starts its own loop and takes over the
        # coverage - which is why a shorter loop alone never lowered the bill:
        # the jobs simply handed the session off to each other. This run has
        # already done its single pass above (enough for the EOD report and the
        # off-hours heartbeat), so it leaves.
        # A cover run is exempt from the ration - it exists precisely to buy
        # the session - and its own cap is claimed below, once the run knows
        # there is a session to cover.
        if not COVER_SESSION and polls_at_start >= RATION_MIN_POLLS:
            print("Ration: today already has %d polls - not starting a second "
                  "loop." % polls_at_start)
            break

        elapsed = time.time() - start_time
        budget = SESSION_BUDGET if COVER_SESSION else LOOP_SECONDS
        if elapsed >= budget:
            print("Loop budget (%ds) exhausted - exiting." % budget)
            break

        if not _in_market_window():
            # A run that lands before the open used to exit after one no-op
            # pass, and with the scheduler firing roughly once a day that was
            # the whole session gone. Sleep until 09:00 instead, as long as the
            # open still fits in this job's budget.
            wait = _seconds_until_open()
            # A cover run has to reach the close, so it may only wait out a short
            # gap before the open: sleeping 30 minutes pre-open and then polling
            # for 345 more would blow past GitHub's 6h job cap and the run would
            # be killed before it ever polled. Such a tick exits instead, and
            # the next scheduled tick (ten minutes later) covers the session.
            max_wait = 120 if COVER_SESSION else int(budget - elapsed)
            if wait is None or wait > max_wait:
                print("Market closed (%s IST) - exiting." % _ist_now().strftime('%H:%M'))
                break
            print("Pre-open: sleeping %ds until 09:00 IST." % wait)
            time.sleep(min(wait, 300) or 1)
            continue

        # Claim the session slot once per run, and only after the window check
        # above has proved there is a session to cover - a dispatch that lands
        # after the close must not spend one of the day's COVER_RUNS_MAX slots.
        # Writing the count immediately means two overlapping runs cannot both
        # take the last slot.
        if COVER_SESSION and not cover_claimed:
            covers = int(state.get("cover_runs_today") or 0)
            if covers >= COVER_RUNS_MAX:
                print("Cover: today already used %d session run(s) - exiting."
                      % covers)
                break
            state["cover_runs_today"] = covers + 1
            save_state(state)
            cover_claimed = True
            print("Cover: session run %d/%d, polling until the close."
                  % (covers + 1, COVER_RUNS_MAX))

        time.sleep(POLL_INTERVAL)


if __name__ == "__main__":
    main()
    if FAILURES:
        print("\n%d alert failure(s) this run:" % len(FAILURES))
        for reason in FAILURES:
            print(" - %s" % reason)
        # Red run on the Actions page: an alert that did not arrive must never
        # look like a successful poll.
        sys.exit(1)

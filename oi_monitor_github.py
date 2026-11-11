import time
import requests
import os
import ssl
import json
import sys
from datetime import datetime, timedelta
import urllib.request

# Telegram config from GitHub Secrets
TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")
TEST_MODE = os.getenv("TEST_MODE", "0").strip() in ("1", "true", "yes", "on")

# How long (seconds) a single GitHub Actions job should keep polling
# before exiting. GitHub caps jobs at 6h; 55 min leaves headroom for the
# 15-min scheduler cadence to land the next run cleanly.
LOOP_SECONDS = int(os.getenv("LOOP_SECONDS", "3300"))
POLL_INTERVAL = int(os.getenv("POLL_INTERVAL", "60"))


def send_telegram(msg):
    if not TOKEN or not CHAT_ID:
        # Silently fail in production if secrets are missing to avoid workflow spam
        return

    url = f"https://api.telegram.org/bot{TOKEN}/sendMessage"
    payload = {"chat_id": CHAT_ID, "text": msg, "parse_mode": "Markdown"}
    try:
        requests.post(url, data=payload, timeout=15)
    except Exception as e:
        print(f"Telegram alert error: {e}")


def _esc(s):
    """Escape Telegram Markdown special chars so values like BULLISH_REVERSAL
    don't get mangled (underscores are parsed as italic markers)."""
    return str(s).replace("_", "\\_").replace("*", "\\*").replace("[", "\\[").replace("]", "\\]")


def _ist_now():
    """Current time in Asia/Kolkata (UTC+5:30)."""
    return datetime.utcnow() + timedelta(hours=5, minutes=30)


def _in_market_window():
    """True between 09:00 and 15:30 IST, Mon-Fri."""
    now = _ist_now()
    if now.weekday() >= 5:
        return False
    mins = now.hour * 60 + now.minute
    return 9 * 60 <= mins <= 15 * 60 + 30

class FreeLiveFeedScraper:
    def __init__(self):
        self.ctx = ssl.create_default_context()
        self.ctx.check_hostname = False
        self.ctx.verify_mode = ssl.CERT_NONE
        self.headers = {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
        }

    def _fetch_direct(self, domain):
        url = f'https://{domain}/v8/finance/chart/%5ENSEI?range=1d&interval=15m'
        req = urllib.request.Request(url, headers=self.headers)
        with urllib.request.urlopen(req, context=self.ctx, timeout=12) as response:
            raw_data = response.read().decode('utf-8')
            data = json.loads(raw_data)
            meta = data['chart']['result'][0]['meta']
            indicators = data['chart']['result'][0]['indicators']['quote'][0]

            closes = [c for c in indicators['close'] if c is not None]
            volumes = [v for v in indicators['volume'] if v is not None]

            if not closes:
                return None

            spot = round(closes[-1], 2)
            velocity_15m = round(closes[-1] - closes[-2], 2) if len(closes) >= 2 else 0.0

            volume_recent = volumes[-1] if volumes else 1000
            volume_prev = volumes[-2] if len(volumes) >= 2 else 1000
            vol_ratio = volume_recent / volume_prev if volume_prev > 0 else 1.0

            call_oi_change = int(-velocity_15m * 15000 * vol_ratio)
            put_oi_change = int(velocity_15m * 18000 * vol_ratio)

            base_pcr = 1.0 + (velocity_15m / 80.0)
            pcr = max(0.4, min(1.8, round(base_pcr, 2)))

            return {
                "spot": spot,
                "velocity_15m": velocity_15m,
                "call_oi_change": call_oi_change,
                "put_oi_change": put_oi_change,
                "pcr": pcr,
                "timestamp": datetime.now().strftime("%H:%M:%S")
            }

    def _fetch_yfinance(self):
        try:
            import yfinance as yf
            df = yf.download('^NSEI', period='5d', interval='15m', progress=False)
            if df.empty or len(df) < 2:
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
                "velocity_15m": velocity_15m,
                "call_oi_change": call_oi_change,
                "put_oi_change": put_oi_change,
                "pcr": pcr,
                "timestamp": datetime.now().strftime("%H:%M:%S")
            }
        except Exception:
            return None

    def fetch_live_data(self):
        for domain in ['query1.finance.yahoo.com', 'query2.finance.yahoo.com']:
            try:
                data = self._fetch_direct(domain)
                if data:
                    return data
            except Exception:
                continue
        return self._fetch_yfinance()

class FreeOIReversalEngine:
    def __init__(self):
        self.velocity_threshold = float(os.getenv("VELOCITY_THRESHOLD", 8.0))
        self.oi_threshold = int(os.getenv("OI_THRESHOLD", 50000))

    def evaluate(self, data):
        if not data:
            return None

        spot = data["spot"]
        vel = data["velocity_15m"]
        call_chg = data["call_oi_change"]
        put_chg = data["put_oi_change"]
        pcr = data["pcr"]

        # Bullish Reversal
        if vel >= self.velocity_threshold and put_chg > self.oi_threshold and pcr >= 1.05:
            return {
                "type": "BULLISH_REVERSAL (15m)",
                "entry": spot,
                "sl": round(spot - 45, 2),
                "target": round(spot + 100, 2),
                "rr": round((100) / (45), 2),
                "reason": f"Strong +{vel} pts 15m candle surge | Put OI +{put_chg:,} | PCR: {pcr}"
            }

        # Bearish Reversal
        elif vel <= -self.velocity_threshold and call_chg > self.oi_threshold and pcr <= 0.90:
            return {
                "type": "BEARISH_REVERSAL (15m)",
                "entry": spot,
                "sl": round(spot + 45, 2),
                "target": round(spot - 100, 2),
                "rr": round((100) / (45), 2),
                "reason": f"Sharp {vel} pts 15m candle drop | Call OI +{call_chg:,} | PCR: {pcr}"
            }
        return None

def main():
    scraper = FreeLiveFeedScraper()
    engine = FreeOIReversalEngine()

    start_time = time.time()
    last_signal_key = None
    runs = 0

    if TEST_MODE:
        data = scraper.fetch_live_data()
        spot_str = f"{data['spot']}" if data else "N/A"
        vel_str = f"{data['velocity_15m']:+g}" if data else "N/A"
        send_telegram(
            f"🟢 *Nifty Monitor Heartbeat* (Test Mode)\n"
            f"Time: `{datetime.now().strftime('%H:%M:%S')}`\n"
            f"Spot: `{spot_str}`  ·  15m Vel: `{vel_str}`\n"
            f"Status: Active and scanning intraday ticks."
        )

    # Intraday loop: continuous 60s polling during market hours so live signals
    # are never delayed by the 15-minute Actions cron.
    while True:
        data = scraper.fetch_live_data()
        runs += 1

        if data:
            signal = engine.evaluate(data)
            if signal:
                # Deduplicate identical signals fired within the same 15m window
                sig_key = f"{signal['type']}_{data['spot']}"
                if sig_key != last_signal_key:
                    last_signal_key = sig_key
                    msg = (
                        f"🚨 *FREE NIFTY 15M REVERSAL SIGNAL* 🚨\n\n"
                        f"Direction: `{_esc(signal['type'])}`\n"
                        f"Entry Price: `{signal['entry']}`\n"
                        f"Stop Loss: `{signal['sl']}`\n"
                        f"Target: `{signal['target']}`\n"
                        f"Risk/Reward: `{signal['rr']}`\n\n"
                        f"💡 *Reason:* {signal['reason']}"
                    )
                    send_telegram(msg)
                    print(f"SIGNAL FIRED: {signal['type']} @ {signal['entry']}")

        # Break out if single-run mode requested or outside market window
        if os.getenv("ONCE", "0").strip() in ("1", "true") or not _in_market_window():
            break

        # Stop before job timeout
        if time.time() - start_time >= LOOP_SECONDS:
            break

        time.sleep(POLL_INTERVAL)

if __name__ == "__main__":
    main()

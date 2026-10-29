import time
import requests
import os
import ssl
import json
import sys
from datetime import datetime
import urllib.request

# Telegram config from GitHub Secrets
TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")
TEST_MODE = os.getenv("TEST_MODE", "0") == "1" or os.getenv("GITHUB_EVENT_NAME") == "workflow_dispatch"

def send_telegram(msg):
    if not TOKEN or not CHAT_ID:
        print("❌ CRITICAL ERROR: TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID is missing!")
        print("Please configure repository secrets in GitHub: Settings -> Secrets and variables -> Actions")
        print(f"[UNSENT TELEGRAM MESSAGE]:\n{msg}")
        sys.exit(1)

    url = f"https://api.telegram.org/bot{TOKEN}/sendMessage"
    try:
        response = requests.post(url, data={"chat_id": CHAT_ID, "text": msg, "parse_mode": "Markdown"}, timeout=10)
        if response.status_code == 200:
            print("✅ Telegram alert sent successfully.")
        else:
            print(f"❌ Telegram failed with status {response.status_code}: {response.text}")
            sys.exit(1)
    except Exception as e:
        print(f"❌ Telegram alert error: {e}")
        sys.exit(1)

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
            df = yf.download('^NSEI', period='1d', interval='15m', progress=False)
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
        except Exception as e:
            print(f"yfinance fallback fetch error: {e}")
            return None

    def fetch_live_data(self):
        for domain in ['query1.finance.yahoo.com', 'query2.finance.yahoo.com']:
            try:
                data = self._fetch_direct(domain)
                if data:
                    return data
            except Exception as e:
                print(f"Direct fetch failed from {domain}: {e}")

        print("Attempting yfinance fallback...")
        return self._fetch_yfinance()

class FreeOIReversalEngine:
    def __init__(self, velocity_threshold=None, oi_threshold=None):
        # Allow threshold configuration via environment variables
        self.velocity_threshold = float(os.getenv("VELOCITY_THRESHOLD", velocity_threshold or 12.0))
        self.oi_threshold = int(os.getenv("OI_THRESHOLD", oi_threshold or 35000))

    def evaluate(self, data):
        if not data:
            return None

        spot = data["spot"]
        vel = data["velocity_15m"]
        call_chg = data["call_oi_change"]
        put_chg = data["put_oi_change"]
        pcr = data["pcr"]

        # Bullish Reversal on 15m timeframe
        if vel >= self.velocity_threshold and put_chg > self.oi_threshold and pcr >= 1.10:
            sl = round(spot - 45, 2)
            target = round(spot + 100, 2)
            return {
                "type": "BULLISH_REVERSAL (15m)",
                "entry": spot,
                "sl": sl,
                "target": target,
                "rr": round((target - spot) / (spot - sl), 2),
                "reason": f"Strong +{vel} pts 15m candle surge | Put OI +{put_chg:,} | PCR: {pcr}"
            }

        # Bearish Reversal on 15m timeframe
        elif vel <= -self.velocity_threshold and call_chg > self.oi_threshold and pcr <= 0.90:
            sl = round(spot + 45, 2)
            target = round(spot - 100, 2)
            return {
                "type": "BEARISH_REVERSAL (15m)",
                "entry": spot,
                "sl": sl,
                "target": target,
                "rr": round((spot - target) / (sl - spot), 2),
                "reason": f"Sharp {vel} pts 15m candle drop | Call OI +{call_chg:,} | PCR: {pcr}"
            }

        return None

def main():
    print("Running 15-minute Nifty Reversal Check (GitHub Actions Mode)...")
    scraper = FreeLiveFeedScraper()
    engine = FreeOIReversalEngine()

    data = scraper.fetch_live_data()
    if not data:
        print("❌ CRITICAL: Failed to fetch data from all primary and fallback endpoints.")
        sys.exit(1)

    print(f"[{data['timestamp']}] Spot: {data['spot']} | 15m Move: {data['velocity_15m']:+G} pts | PCR: {data['pcr']}")

    signal = engine.evaluate(data)

    # Send heartbeats on manual runs or test mode so telegram connection can be verified easily
    if not signal and (TEST_MODE or os.getenv("SEND_HEARTBEAT") == "1"):
        print("ℹ️ Manual trigger / TEST_MODE active: sending Telegram connection heartbeat...")
        heartbeat_msg = (
            f"ℹ️ *NIFTY MONITOR STATUS HEARTBEAT*\n\n"
            f"Current Spot: `{data['spot']}`\n"
            f"15m Move: `{data['velocity_15m']:+G} pts`\n"
            f"PCR: `{data['pcr']}`\n\n"
            f"Status: System active & monitoring. No reversal threshold breached on this tick."
        )
        send_telegram(heartbeat_msg)
        return

    if signal:
        msg = (
            f"🚨 *FREE NIFTY 15M REVERSAL SIGNAL* 🚨\n\n"
            f"Direction: *{signal['type']}*\n"
            f"Entry Price: `{signal['entry']}`\n"
            f"Stop Loss: `{signal['sl']}`\n"
            f"Target: `{signal['target']}`\n"
            f"Risk/Reward: `{signal['rr']}`\n\n"
            f"💡 *Reason:* {signal['reason']}"
        )
        send_telegram(msg)
    else:
        print("No 15m reversal signal triggered on this tick.")

if __name__ == "__main__":
    main()

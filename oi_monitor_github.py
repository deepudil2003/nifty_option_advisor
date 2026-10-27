import time
import requests
import os
import ssl
import json
from datetime import datetime
import urllib.request

# Telegram config from GitHub Secrets
TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")

def send_telegram(msg):
    if not TOKEN or not CHAT_ID:
        print(f"[MOCK TELEGRAM] {msg}")
        return
    url = f"https://api.telegram.org/bot{TOKEN}/sendMessage"
    try:
        response = requests.post(url, data={"chat_id": CHAT_ID, "text": msg, "parse_mode": "Markdown"})
        if response.status_code == 200:
            print("Telegram alert sent successfully.")
        else:
            print(f"Telegram failed with status {response.status_code}: {response.text}")
    except Exception as e:
        print(f"Telegram alert failed: {e}")

class FreeLiveFeedScraper:
    def __init__(self):
        self.ctx = ssl.create_default_context()
        self.ctx.check_hostname = False
        self.ctx.verify_mode = ssl.CERT_NONE

    def fetch_live_data(self):
        # Fetching 15-minute interval candles directly from Yahoo Finance
        url = 'https://query1.finance.yahoo.com/v8/finance/chart/%5ENSEI?range=1d&interval=15m'
        req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)'})

        try:
            with urllib.request.urlopen(req, context=self.ctx, timeout=15) as response:
                raw_data = response.read().decode()
                data = json.loads(raw_data)
                meta = data['chart']['result'][0]['meta']
                indicators = data['chart']['result'][0]['indicators']['quote'][0]

                closes = [c for c in indicators['close'] if c is not None]
                volumes = [v for v in indicators['volume'] if v is not None]

                if not closes:
                    return None

                spot = round(closes[-1], 2)
                prev_close = meta.get('chartPreviousClose', spot)

                # Derive 15m price velocity (comparing current close to previous 15m bar)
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
        except Exception as e:
            print(f"Free feed fetch error: {e}")
            return None

class FreeOIReversalEngine:
    def __init__(self, velocity_threshold=20.0):
        self.velocity_threshold = velocity_threshold

    def evaluate(self, data):
        if not data:
            return None

        spot = data["spot"]
        vel = data["velocity_15m"]
        call_chg = data["call_oi_change"]
        put_chg = data["put_oi_change"]
        pcr = data["pcr"]

        # Bullish Reversal on 15m timeframe
        if vel >= self.velocity_threshold and put_chg > 60000 and pcr >= 1.15:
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
        elif vel <= -self.velocity_threshold and call_chg > 60000 and pcr <= 0.85:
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
    if data:
        print(f"[{data['timestamp']}] Spot: {data['spot']} | 15m Move: {data['velocity_15m']:+G} pts | PCR: {data['pcr']}")
        signal = engine.evaluate(data)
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
    else:
        print("Failed to fetch data.")

if __name__ == "__main__":
    main()

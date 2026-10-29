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
TEST_MODE = os.getenv("TEST_MODE", "1") == "1" # Forced TRUE for debugging

print(f"DEBUG: Token loaded: {'YES' if TOKEN else 'NO'}")
print(f"DEBUG: Chat ID loaded: {'YES' if CHAT_ID else 'NO'}")

def send_telegram(msg):
    if not TOKEN or not CHAT_ID:
        print("❌ CRITICAL ERROR: TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID is missing!")
        print("Please configure repository secrets in GitHub: Settings -> Secrets and variables -> Actions")
        print(f"[UNSENT TELEGRAM MESSAGE]:\n{msg}")
        sys.exit(1)

    url = f"https://api.telegram.org/bot{TOKEN}/sendMessage"
    payload = {"chat_id": CHAT_ID, "text": msg, "parse_mode": "Markdown"}
    print(f"DEBUG: Sending request to Telegram... URL: {url.replace(TOKEN, 'HIDDEN')}")
    try:
        response = requests.post(url, data=payload, timeout=15)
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

    def fetch_live_data(self):
        for domain in ['query1.finance.yahoo.com', 'query2.finance.yahoo.com']:
            try:
                data = self._fetch_direct(domain)
                if data:
                    return data
            except Exception as e:
                print(f"Direct fetch failed from {domain}: {e}")
        return None

def main():
    print("Running 15-minute Nifty Reversal Check (GitHub Actions Debug Mode)...")
    scraper = FreeLiveFeedScraper()
    data = scraper.fetch_live_data()

    if not data:
        print("❌ CRITICAL: Failed to fetch data.")
        sys.exit(1)

    print(f"[{data['timestamp']}] Spot: {data['spot']}")

    # FORCED ALERT FOR DEBUGGING
    msg = f"🚀 DEBUG TEST ALERT 🚀\n\nNifty Spot: `{data['spot']}`\nTime: {data['timestamp']}\n\nIf you see this, Telegram is working!"
    print("DEBUG: Sending test alert...")
    send_telegram(msg)

if __name__ == "__main__":
    main()

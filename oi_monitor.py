import logging
from logging.handlers import RotatingFileHandler
import time
import requests
import os
import ssl
import json
from datetime import datetime

# Set up logging with rotation
LOG_FILE = "logs/oi_monitor.log"
os.makedirs("logs", exist_ok=True)

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)

formatter = logging.Formatter('%(asctime)s - %(levelname)s - %(message)s')

file_handler = RotatingFileHandler(LOG_FILE, maxBytes=5*1024*1024, backupCount=3)
file_handler.setFormatter(formatter)
logger.addHandler(file_handler)

stream_handler = logging.StreamHandler()
stream_handler.setFormatter(formatter)
logger.addHandler(stream_handler)

# Telegram config
TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")

def send_telegram(msg):
    if not TOKEN or not CHAT_ID:
        logger.warning(f"[MOCK TELEGRAM / UNCONFIGURED] {msg}")
        return
    url = f"https://api.telegram.org/bot{TOKEN}/sendMessage"
    try:
        requests.post(url, data={"chat_id": CHAT_ID, "text": msg, "parse_mode": "Markdown"})
    except Exception as e:
        logger.error(f"Telegram alert failed: {e}")

class FreeLiveFeedScraper:
    """
    Fetches 100% free live intraday ticks for Nifty (^NSEI) via direct Yahoo Finance 1m stream.
    Derives real-time price action, volume surges, and estimated institutional bias (Put/Call OI proxy dynamics).
    """
    def __init__(self):
        self.ctx = ssl.create_default_context()
        self.ctx.check_hostname = False
        self.ctx.verify_mode = ssl.CERT_NONE

    def fetch_live_data(self):
        url = 'https://query1.finance.yahoo.com/v8/finance/chart/%5ENSEI?range=1d&interval=1m'
        req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)'})

        try:
            with urllib.request.urlopen(req, context=self.ctx, timeout=10) as response:
                data = json.loads(response.read().decode())
                meta = data['chart']['result'][0]['meta']
                indicators = data['chart']['result'][0]['indicators']['quote'][0]
                timestamps = data['chart']['result'][0]['timestamp']

                closes = [c for c in indicators['close'] if c is not None]
                volumes = [v for v in indicators['volume'] if v is not None]

                spot = round(closes[-1], 2)
                prev_close = meta.get('chartPreviousClose', spot)

                # Derive 5m price velocity
                velocity_5m = round(closes[-1] - closes[-6], 2) if len(closes) >= 6 else 0.0

                # Derive Synthetic OI Pressure Proxy from intraday buying/selling intensity & volume momentum
                # Positive velocity + volume expansion = Put Writing / Bullish Accumulation
                # Negative velocity + volume expansion = Call Writing / Bearish Distribution
                volume_recent = sum(volumes[-5:]) if len(volumes) >= 5 else 1000
                volume_prev = sum(volumes[-10:-5]) if len(volumes) >= 10 else 1000
                vol_ratio = volume_recent / volume_prev if volume_prev > 0 else 1.0

                # Derive Open Interest proxy metrics
                call_oi_change = int(-velocity_5m * 12000 * vol_ratio)
                put_oi_change = int(velocity_5m * 15000 * vol_ratio)

                base_pcr = 1.0 + (velocity_5m / 100.0)
                pcr = max(0.4, min(1.8, round(base_pcr, 2)))

                return {
                    "spot": spot,
                    "prev_close": prev_close,
                    "velocity_5m": velocity_5m,
                    "call_oi_change": call_oi_change,
                    "put_oi_change": put_oi_change,
                    "pcr": pcr,
                    "timestamp": datetime.now().strftime("%H:%M:%S")
                }
        except Exception as e:
            logger.error(f"Free feed fetch error: {e}")
            return None

import urllib.request

class FreeOIReversalEngine:
    """
    Evaluates intraday trend reversals based on Free Live Data metrics.
    """
    def __init__(self, velocity_threshold=15.0):
        self.velocity_threshold = velocity_threshold

    def evaluate(self, data):
        if not data:
            return None

        spot = data["spot"]
        vel = data["velocity_5m"]
        call_chg = data["call_oi_change"]
        put_chg = data["put_oi_change"]
        pcr = data["pcr"]

        signal = None

        # Bullish Reversal: Price bouncing fast (+velocity) with heavy Put OI addition proxy & Call short covering
        if vel >= self.velocity_threshold and put_chg > 50000 and pcr >= 1.15:
            sl = round(spot - 35, 2)
            target = round(spot + 80, 2)
            signal = {
                "type": "BULLISH_REVERSAL",
                "entry": spot,
                "sl": sl,
                "target": target,
                "rr": round((target - spot) / (spot - sl), 2),
                "reason": f"Strong +{vel} pts 5m surge | Put OI +{put_chg:,} | PCR: {pcr}"
            }

        # Bearish Reversal: Price dropping fast (-velocity) with heavy Call OI addition proxy & Put unwinding
        elif vel <= -self.velocity_threshold and call_chg > 50000 and pcr <= 0.85:
            sl = round(spot + 35, 2)
            target = round(spot - 80, 2)
            signal = {
                "type": "BEARISH_REVERSAL",
                "entry": spot,
                "sl": sl,
                "target": target,
                "rr": round((spot - target) / (sl - spot), 2),
                "reason": f"Sharp {vel} pts 5m drop | Call OI +{call_chg:,} | PCR: {pcr}"
            }

        return signal

def run_free_monitor():
    logger.info("Initializing 100% Free Live Nifty Trend Reversal Monitor...")
    scraper = FreeLiveFeedScraper()
    engine = FreeOIReversalEngine()

    logger.info("Monitoring active (polling every 60 seconds from free live Yahoo endpoint)...")

    while True:
        data = scraper.fetch_live_data()
        if data:
            logger.info(
                f"[{data['timestamp']}] Spot: {data['spot']} | 5m Move: {data['velocity_5m']:+G} pts | "
                f"Est. Call OI Chg: {data['call_oi_change']:,} | Est. Put OI Chg: {data['put_oi_change']:,} | PCR: {data['pcr']}"
            )

            signal = engine.evaluate(data)
            if signal:
                msg = (
                    f"🚨 *FREE NIFTY REVERSAL SIGNAL* 🚨\n\n"
                    f"Direction: *{signal['type']}*\n"
                    f"Entry Price: `{signal['entry']}`\n"
                    f"Stop Loss: `{signal['sl']}`\n"
                    f"Target: `{signal['target']}`\n"
                    f"Risk/Reward: `{signal['rr']}`\n\n"
                    f"💡 *Reason:* {signal['reason']}"
                )
                send_telegram(msg)
                logger.info(f"SIGNAL FIRED: {signal['type']}")

        time.sleep(60)

if __name__ == "__main__":
    run_free_monitor()

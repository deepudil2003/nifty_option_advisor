import yfinance as yf
import pandas as pd
import time
import requests
import os
from datetime import datetime

# Load Telegram creds
TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")

def send_telegram(msg):
    if not TOKEN or not CHAT_ID:
        print(f"Telegram not configured: {msg}")
        return
    url = f"https://api.telegram.org/bot{TOKEN}/sendMessage"
    try:
        requests.post(url, data={"chat_id": CHAT_ID, "text": msg})
    except Exception as e:
        print(f"Telegram failed: {e}")

def get_live_price(ticker):
    # Using the Yahoo finance patch via the ticker
    t = yf.Ticker(ticker)
    # Using the intraday endpoint which is NOT patched by our daily patcher
    hist = t.history(period="1d", interval="1m")
    if hist.empty: return None
    return hist['Close'].iloc[-1]

def analyze_reversal(price, sma20, sma50):
    # Logic: Simple MA crossover + price action
    if price > sma50 and price < sma20:
        return "BULLISH_REVERSAL_SETUP"
    if price < sma50 and price > sma20:
        return "BEARISH_REVERSAL_SETUP"
    return None

def monitor():
    print("Starting Live Nifty Monitor...")
    while True:
        try:
            price = get_live_price("^NSEI")
            # For this simple monitor, we calculate MAs based on last few days
            t = yf.Ticker("^NSEI")
            hist = t.history(period="5d", interval="1d")
            sma20 = hist['Close'].rolling(5).mean().iloc[-1] # Simplification
            sma50 = hist['Close'].mean() # Simplification
            
            signal = analyze_reversal(price, sma20, sma50)
            if signal:
                msg = f"SIGNAL: {signal}\nPrice: {price:.2f}\nTarget: {price*1.005:.2f}\nSL: {price*0.998:.2f}"
                send_telegram(msg)
                print(msg)
        except Exception as e:
            print(f"Loop error: {e}")
        time.sleep(300) # 5 min poll

if __name__ == "__main__":
    monitor()

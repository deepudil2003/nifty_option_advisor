import os
import json
import requests
from datetime import datetime
import urllib.request
import ssl
import yfinance as yf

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


def _esc(s):
    """Escape Telegram Markdown special chars so values like BULLISH_REVERSAL
    don't get mangled (underscores are parsed as italic markers)."""
    return str(s).replace("*", "\\*").replace("[", "\\[").replace("]", "\\]")

def _label(s):
    """Display-friendly version of a signal type/status: underscores -> spaces.
    Telegram renders escaped underscores (\\_) with a visible backslash, so the
    robust fix is to simply not send underscores to Telegram at all."""
    return str(s).replace("_", " ")

def load_ledger():
    if not os.path.exists(LEDGER_PATH):
        return {"meta": {"total_trades": 0, "net_pnl": 0.0}, "positions": [], "daily_history": []}
    with open(LEDGER_PATH, "r") as f:
        return json.load(f)

def save_ledger(data):
    with open(LEDGER_PATH, "w") as f:
        json.dump(data, f, indent=2)

def fetch_live_data():
    try:
        df = yf.download('^NSEI', period='5d', interval='15m', progress=False)
        if df.empty or len(df) < 2:
            return None
        close_col = df['Close']
        if hasattr(close_col, 'columns'):
            close_col = close_col.iloc[:, 0]
        closes = close_col.dropna().tolist()
        spot = round(float(closes[-1]), 2)
        velocity = round(float(closes[-1] - closes[-2]), 2)
        vol_ratio = 1.2 # Proxy
        pcr = max(0.4, min(1.8, round(1.0 + (velocity / 80.0), 2)))
        return {
            "spot": spot,
            "velocity_15m": velocity,
            "call_oi_change": int(-velocity * 15000 * vol_ratio),
            "put_oi_change": int(velocity * 18000 * vol_ratio),
            "pcr": pcr,
            "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        }
    except Exception as e:
        print(f"Fetch error: {e}")
        return None

def run_engine():
    ledger = load_ledger()
    data = fetch_live_data()
    if not data:
        print("Failed to fetch market data.")
        return

    spot = data["spot"]
    vel = data["velocity_15m"]
    pcr = data["pcr"]
    put_chg = data["put_oi_change"]
    call_chg = data["call_oi_change"]

    active_positions = [p for p in ledger["positions"] if p["status"] == "OPEN"]

    # 1. Manage Active Positions (Check SL / Target)
    unrealized = 0.0
    for pos in active_positions:
        pnl = 0.0
        closed = False
        if pos["type"] == "BULLISH_REVERSAL (15m)":
            if spot <= pos["sl"]:
                pnl = spot - pos["entry"]
                pos["status"] = "CLOSED_SL"
                closed = True
            elif spot >= pos["target"]:
                pnl = spot - pos["entry"]
                pos["status"] = "CLOSED_TARGET"
                closed = True
            else:
                # Mark-to-market: book the intraday P/L so the dashboard
                # and daily report never show a flat ₹0 on an open trade.
                pnl = spot - pos["entry"]
        elif pos["type"] == "BEARISH_REVERSAL (15m)":
            if spot >= pos["sl"]:
                pnl = pos["entry"] - spot
                pos["status"] = "CLOSED_SL"
                closed = True
            elif spot <= pos["target"]:
                pnl = pos["entry"] - spot
                pos["status"] = "CLOSED_TARGET"
                closed = True
            else:
                pnl = pos["entry"] - spot

        pos["current_price"] = spot
        pos["pnl"] = round(pnl * 25, 2)  # Nifty lot size multiplier

        if closed:
            pos["exit_price"] = spot
            ledger["meta"]["net_pnl"] = round(ledger["meta"]["net_pnl"] + pos["pnl"], 2)
            msg = (
                f"📢 *PAPER180 TRADE CLOSED* 📢\n\n"
                f"Type: `{_esc(_label(pos['type']))}`\n"
                f"Exit Price: `{spot}`\n"
                f"P&L: `Rs. {pos['pnl']:+,.2f}`\n"
                f"Status: `{_esc(_label(pos['status']))}`"
            )
            send_telegram(msg)
        else:
            unrealized += pos["pnl"]

    # Expose unrealized MTM so the dashboard/reporter can show it without
    # polluting net_pnl (which is realized-only).
    ledger["meta"]["unrealized_pnl"] = round(unrealized, 2)

    # 2. Open New Position if none active and signal triggers
    if not active_positions:
        signal = None
        if vel >= 8.0 and put_chg > 50000 and pcr >= 1.05:
            signal = {
                "type": "BULLISH_REVERSAL (15m)",
                "entry": spot,
                "sl": round(spot - 45, 2),
                "target": round(spot + 100, 2)
            }
        elif vel <= -8.0 and call_chg > 50000 and pcr <= 0.90:
            signal = {
                "type": "BEARISH_REVERSAL (15m)",
                "entry": spot,
                "sl": round(spot + 45, 2),
                "target": round(spot - 100, 2)
            }

        if signal:
            new_pos = {
                "id": len(ledger["positions"]) + 1,
                "timestamp": data["timestamp"],
                "type": signal["type"],
                "entry": signal["entry"],
                "sl": signal["sl"],
                "target": signal["target"],
                "status": "OPEN",
                "pnl": 0.0
            }
            ledger["positions"].append(new_pos)
            ledger["meta"]["total_trades"] += 1

            msg = (
                f"🤖 *PAPER180 AUTO-TRADE ENTERED* 🤖\n\n"
                f"Direction: `{_esc(_label(signal['type']))}`\n"
                f"Entry Price: `{signal['entry']}`\n"
                f"Stop Loss: `{signal['sl']}`\n"
                f"Target: `{signal['target']}`\n\n"
                f"💡 Managed 100% on Cloud via GitHub Actions."
            )
            send_telegram(msg)

    save_ledger(ledger)

if __name__ == "__main__":
    run_engine()

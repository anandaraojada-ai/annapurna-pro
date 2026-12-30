import asyncio
import datetime
import math
import os
import pytz
import requests
from contextlib import asynccontextmanager
from fastapi import FastAPI, Query
from fastapi.responses import FileResponse
from fastapi.middleware.gzip import GZipMiddleware
from config import (
    WATCHLIST, GANN_SPOT_ANGLES, GANN_OPTION_ANGLES,
    FYERS_CLIENT_ID, FYERS_ACCESS_TOKEN,
    TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID,
    SCAN_INTERVAL_SECONDS, ALERT_COOLDOWN_MINUTES
)

# అలర్ట్ కూల్-డౌన్ ట్రాకర్ & సిగ్నల్స్ మెమరీ
LAST_ALERTS = {}
RECENT_SIGNALS = []

def is_market_open(category: str = "Indexes") -> bool:
    """మార్కెట్ సమయాలను (NSE/BSE vs MCX) వేర్వేరుగా చెక్ చేస్తుంది"""
    ist = pytz.timezone('Asia/Kolkata')
    now = datetime.datetime.now(ist)
    if now.weekday() >= 5:
        return False
    t = now.time()
    if category == "MCX":
        return datetime.time(9, 0) <= t <= datetime.time(23, 30)
    return datetime.time(9, 15) <= t <= datetime.time(15, 30)

def get_symbol_info(sym: str):
    for cat, items in WATCHLIST.items():
        if sym in items:
            return cat, items[sym]
    return "Indexes", WATCHLIST["Indexes"]["NIFTY"]

def calculate_gann_levels(base_price: float, step: float = 1.0, is_option: bool = False):
    """Gann Square of 9 లెవెల్స్ (స్పాట్: 360°, ఆప్షన్స్: 1080°)"""
    angles = GANN_OPTION_ANGLES if is_option else GANN_SPOT_ANGLES
    root = math.sqrt(base_price)
    levels = {"support": [], "resistance": []}
    for angle in angles:
        factor = (angle / 180.0) * step
        levels["resistance"].append({
            "angle": f"{angle}°",
            "price": round((root + factor) ** 2, 2)
        })
        if root - factor > 0:
            levels["support"].append({
                "angle": f"{angle}°",
                "price": round((root - factor) ** 2, 2)
            })
    return levels

def send_telegram_alert(text: str):
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        print(f"[Telegram Mock] {text}")
        return
    try:
        url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
        requests.post(url, json={
            "chat_id": TELEGRAM_CHAT_ID,
            "text": text,
            "parse_mode": "HTML"
        }, timeout=10)
    except Exception as e:
        print(f"Telegram Error: {e}")

def check_symbol_signal(category: str, symbol: str):
    if not is_market_open(category):
        return

    _, info = get_symbol_info(symbol)
    now = datetime.datetime.now(pytz.timezone('Asia/Kolkata'))
    last_time = LAST_ALERTS.get(symbol)
    if last_time and (now - last_time).total_seconds() < ALERT_COOLDOWN_MINUTES * 60:
        return

    print(f"[{now.strftime('%H:%M:%S')}] Scanning {symbol} ({info['name']})...")

async def background_scanner():
    print("🚀 అన్నపూర్ణ బ్యాక్‌గ్రౌండ్ స్కానర్ ప్రారంభమైంది!")
    while True:
        try:
            for cat, items in WATCHLIST.items():
                if is_market_open(cat):
                    for sym in items.keys():
                        await asyncio.to_thread(check_symbol_signal, cat, sym)
                        await asyncio.sleep(2)
        except Exception as e:
            print(f"Scanner Error: {e}")
        await asyncio.sleep(SCAN_INTERVAL_SECONDS)

@asynccontextmanager
async def lifespan(app: FastAPI):
    task = asyncio.create_task(background_scanner())
    yield
    task.cancel()

app = FastAPI(title="Annapurna Trading Pro", lifespan=lifespan)
app.add_middleware(GZipMiddleware, minimum_size=1000)

@app.get("/")
async def serve_ui():
    file_path = os.path.join(os.path.dirname(__file__), "index.html")
    return FileResponse(file_path)

@app.get("/academy")
async def serve_academy():
    file_path = os.path.join(os.path.dirname(__file__), "gann_academy.html")
    return FileResponse(file_path)

@app.get("/health")
async def health():
    return {"status": "alive", "app": "Annapurna Pro", "scanner": "running"}

@app.get("/api/watchlist")
async def get_watchlist():
    return WATCHLIST

@app.get("/api/dashboard")
async def get_dashboard(symbol: str = Query("NIFTY")):
    _, info = get_symbol_info(symbol)
    demo_prices = {
        "NIFTY": 24520.50, "BANKNIFTY": 52140.20, "SENSEX": 80610.15,
        "CRUDEOIL": 6240.00, "NATURALGAS": 215.40, "RELIANCE": 2485.10
    }
    spot_ltp = demo_prices.get(symbol, 24500.0)
    opt_ltp = 135.0
    atm_strike = round(spot_ltp / info["strike_step"]) * info["strike_step"]

    spot_gann = calculate_gann_levels(spot_ltp, info["gann_spot_step"], is_option=False)
    opt_gann = calculate_gann_levels(opt_ltp, info["gann_opt_step"], is_option=True)

    t1_res = opt_gann["resistance"][0]  # 90°
    t2_res = opt_gann["resistance"][1]  # 180°

    return {
        "symbol": symbol,
        "name": info["name"],
        "spot_ltp": spot_ltp,
        "atm_strike": atm_strike,
        "sl_points": info["sl_points"],
        "spot_gann": spot_gann,
        "opt_gann": opt_gann,
        "indicators": {
            "trend": "BULLISH",
            "vwap": round(spot_ltp - 35, 2),
            "pdh": round(spot_ltp + 95, 2),
            "pdl": round(spot_ltp - 125, 2),
            "ob_zone": f"{round(spot_ltp - 25)} - {round(spot_ltp - 10)}",
            "rsi": 58.4,
            "rsi_ema": 54.1,
            "pcr": 1.15,
            "gex": "+12.4K (Positive)",
            "dex": "+1.15 (Bullish Bias)",
        },
        "option_chain": [
            {"strike": atm_strike - info["strike_step"], "ce_oi": 12, "pe_oi": 38, "chg_oi": "+8.2K"},
            {"strike": atm_strike, "ce_oi": 24, "pe_oi": 45, "chg_oi": "+14.5K"},
            {"strike": atm_strike + info["strike_step"], "ce_oi": 42, "pe_oi": 19, "chg_oi": "-4.1K"},
        ],
        "signals": RECENT_SIGNALS or [
            {
                "symbol": symbol,
                "action": "DEMO ONLY — CE BUY",
                "strike": f"{symbol} {atm_strike} CE",
                "entry": f"{opt_ltp}",
                "sl": f"{round(opt_ltp - info['sl_points'][0], 2)} ({info['sl_points'][0]} pts)",
                "target": f"T1: {t1_res['price']} ({t1_res['angle']}) | T2: {t2_res['price']} ({t2_res['angle']})",
                "reason": "Gann సపోర్ట్ + 1m OB + RSI/EMA క్రాస్ (డెమో డేటా)",
                "time": datetime.datetime.now(pytz.timezone('Asia/Kolkata')).strftime("%I:%M %p")
            }
        ]
    }

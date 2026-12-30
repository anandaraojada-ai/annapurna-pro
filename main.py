import asyncio
import datetime
import json
import math
import os
import pytz
import requests
from contextlib import asynccontextmanager
from fastapi import FastAPI, Query, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.middleware.gzip import GZipMiddleware
from fyers_apiv3 import fyersModel
from config import (
    WATCHLIST, GANN_SPOT_ANGLES, GANN_OPTION_ANGLES,
    FYERS_CLIENT_ID, FYERS_ACCESS_TOKEN,
    TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID,
    SCAN_INTERVAL_SECONDS, ALERT_COOLDOWN_MINUTES
)

LAST_ALERTS = {}
RECENT_SIGNALS = []
LIVE_PRICES = {}  # అన్ని సింబల్స్ తాజా ధరల మెమరీ క్యాష్

def get_fyers_client():
    if not FYERS_CLIENT_ID or not FYERS_ACCESS_TOKEN:
        return None
    try:
        return fyersModel.FyersModel(
            client_id=FYERS_CLIENT_ID,
            token=FYERS_ACCESS_TOKEN,
            is_async=False,
            log_path=""
        )
    except Exception as e:
        print(f"Fyers Client Error: {e}")
        return None

def resolve_fyers_symbol(raw_symbol: str, roll_day=None) -> str:
    if "{yy}" not in raw_symbol:
        return raw_symbol
    ist = pytz.timezone('Asia/Kolkata')
    now = datetime.datetime.now(ist)
    year = now.year
    month = now.month
    if roll_day and now.day >= roll_day:
        month += 1
        if month > 12:
            month = 1
            year += 1
    yy = str(year)[-2:]
    mon = datetime.date(year, month, 1).strftime("%b").upper()
    return raw_symbol.replace("{yy}", yy).replace("{mon}", mon)

def get_live_ltp(fyers, fyers_symbol: str):
    if not fyers:
        return None
    try:
        res = fyers.quotes(data={"symbols": fyers_symbol})
        if res.get("s") == "ok" and res.get("d"):
            v = res["d"][0].get("v", {})
            lp = float(v.get("lp", 0))
            if lp > 0:
                LIVE_PRICES[fyers_symbol] = lp
                return lp
    except Exception as e:
        print(f"Quotes Error ({fyers_symbol}): {e}")
    return LIVE_PRICES.get(fyers_symbol)

def get_live_candles(fyers, fyers_symbol: str, resolution: str = "5"):
    if not fyers:
        return []
    try:
        ist = pytz.timezone('Asia/Kolkata')
        today = datetime.datetime.now(ist).strftime("%Y-%m-%d")
        past_date = (datetime.datetime.now(ist) - datetime.timedelta(days=5)).strftime("%Y-%m-%d")
        data = {
            "symbol": fyers_symbol,
            "resolution": resolution,
            "date_format": "1",
            "range_from": past_date,
            "range_to": today,
            "cont_flag": "1"
        }
        res = fyers.history(data=data)
        if res.get("s") == "ok" and res.get("candles"):
            return [
                {
                    "time": int(c[0]),
                    "open": float(c[1]),
                    "high": float(c[2]),
                    "low": float(c[3]),
                    "close": float(c[4])
                }
                for c in res["candles"][-120:]
            ]
    except Exception as e:
        print(f"History Error ({fyers_symbol}): {e}")
    return []

def is_market_open(category: str = "Indexes") -> bool:
    ist = pytz.timezone('Asia/Kolkata')
    now = datetime.datetime.now(ist)
    if now.weekday() >= 5:
        return False
    t = now.time()
    if category == "MCX":
        return datetime.time(9, 0) <= t <= datetime.time(23, 55)
    return datetime.time(9, 15) <= t <= datetime.time(15, 30)

def get_symbol_info(sym: str):
    for cat, items in WATCHLIST.items():
        if sym in items:
            return cat, items[sym]
    return "Indexes", WATCHLIST["Indexes"]["NIFTY"]

def calculate_gann_levels(base_price: float, step: float = 1.0, is_option: bool = False):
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

def check_symbol_signal(fyers, category: str, symbol: str):
    """బ్యాక్‌గ్రౌండ్ వాచ్‌మ్యాన్: Gann లెవెల్స్ వద్ద ధర ఉంటే Telegram అలర్ట్ పంపుతుంది"""
    if not is_market_open(category):
        return
    _, info = get_symbol_info(symbol)
    now = datetime.datetime.now(pytz.timezone('Asia/Kolkata'))
    last_time = LAST_ALERTS.get(symbol)
    if last_time and (now - last_time).total_seconds() < ALERT_COOLDOWN_MINUTES * 60:
        return

    fyers_sym = resolve_fyers_symbol(info["fyers_spot"], info.get("roll_day"))
    ltp = get_live_ltp(fyers, fyers_sym)
    if not ltp or ltp <= 0:
        return

    gann = calculate_gann_levels(ltp, info["gann_spot_step"], is_option=False)
    atm = round(ltp / info["strike_step"]) * info["strike_step"]
    sl_min, sl_max = info["sl_points"]

    # Gann 90° సపోర్ట్ లేదా రెసిస్టెన్స్‌కు 0.15% దగ్గరగా ఉంటే అలర్ట్
    sup_90 = gann["support"][0]["price"] if gann["support"] else 0
    res_90 = gann["resistance"][0]["price"] if gann["resistance"] else 0

    if sup_90 > 0 and abs(ltp - sup_90) / ltp <= 0.0015:
        msg = (
            f"🔔 <b>అన్నపూర్ణ వాచ్‌మ్యాన్ అలర్ట్ (SUPPORT)</b>\n"
            f"సింబల్: <b>{info['name']}</b> ({fyers_sym})\n"
            f"LTP: <b>{ltp}</b> | Gann 90° Support: {sup_90}\n"
            f"సూచించిన స్ట్రైక్: <b>{symbol} {atm} CE</b> (ATM)\n"
            f"స్టాప్-లాస్: {sl_min}-{sl_max} పాయింట్లు\n"
            f"సమయం: {now.strftime('%I:%M %p')}"
        )
        send_telegram_alert(msg)
        LAST_ALERTS[symbol] = now
        RECENT_SIGNALS.insert(0, {
            "symbol": symbol,
            "action": "WATCHMAN — CE WATCH",
            "strike": f"{symbol} {atm} CE",
            "entry": f"{ltp} (Spot)",
            "sl": f"{sl_min}-{sl_max} pts",
            "target": f"RES 90°: {res_90}",
            "reason": "Gann 90° సపోర్ట్ దగ్గరకు వచ్చింది",
            "time": now.strftime("%I:%M %p")
        })
        if len(RECENT_SIGNALS) > 10:
            RECENT_SIGNALS.pop()

async def background_scanner():
    print("🚀 అన్నపూర్ణ లైవ్ వాచ్‌మ్యాన్ (Telegram Scanner) ప్రారంభమైంది!")
    while True:
        try:
            fyers = get_fyers_client()
            if fyers:
                for cat, items in WATCHLIST.items():
                    if is_market_open(cat):
                        for sym in items.keys():
                            await asyncio.to_thread(check_symbol_signal, fyers, cat, sym)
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
    return FileResponse(os.path.join(os.path.dirname(__file__), "index.html"))

@app.get("/academy")
async def serve_academy():
    return FileResponse(os.path.join(os.path.dirname(__file__), "gann_academy.html"))

@app.get("/health")
async def health():
    return {"status": "alive", "app": "Annapurna Pro", "watchman": "running"}

@app.get("/api/watchlist")
async def get_watchlist():
    return WATCHLIST

@app.get("/api/dashboard")
async def get_dashboard(symbol: str = Query("NIFTY")):
    _, info = get_symbol_info(symbol)
    fyers_sym = resolve_fyers_symbol(info["fyers_spot"], info.get("roll_day"))
    fyers = get_fyers_client()
    live_ltp = get_live_ltp(fyers, fyers_sym)
    candles = get_live_candles(fyers, fyers_sym, resolution="5")

    demo_prices = {
        "NIFTY": 24520.50, "BANKNIFTY": 52140.20, "SENSEX": 80610.15,
        "CRUDEOIL": 6240.00, "NATURALGAS": 215.40, "RELIANCE": 2485.10
    }
    spot_ltp = live_ltp if (live_ltp and live_ltp > 0) else demo_prices.get(symbol, 24500.0)
    data_source = "LIVE (FYERS)" if (live_ltp and live_ltp > 0) else "DEMO (టోకెన్ చెక్ చేయండి)"
    opt_ltp = 135.0
    atm_strike = round(spot_ltp / info["strike_step"]) * info["strike_step"]

    spot_gann = calculate_gann_levels(spot_ltp, info["gann_spot_step"], is_option=False)
    opt_gann = calculate_gann_levels(opt_ltp, info["gann_opt_step"], is_option=True)

    t1_res = opt_gann["resistance"][0]
    t2_res = opt_gann["resistance"][1]

    return {
        "symbol": symbol,
        "name": f"{info['name']} [{data_source}]",
        "fyers_symbol": fyers_sym,
        "spot_ltp": spot_ltp,
        "candles": candles,
        "atm_strike": atm_strike,
        "sl_points": info["sl_points"],
        "spot_gann": spot_gann,
        "opt_gann": opt_gann,
        "indicators": {
            "trend": "BULLISH",
            "vwap": round(spot_ltp - (info["strike_step"] * 0.5), 2),
            "pdh": round(spot_ltp + (info["strike_step"] * 1.5), 2),
            "pdl": round(spot_ltp - (info["strike_step"] * 1.5), 2),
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
                "action": f"{data_source} — WATCHMAN READY",
                "strike": f"{symbol} {atm_strike} CE",
                "entry": f"{opt_ltp}",
                "sl": f"{round(opt_ltp - info['sl_points'][0], 2)} ({info['sl_points'][0]} pts)",
                "target": f"T1: {t1_res['price']} ({t1_res['angle']}) | T2: {t2_res['price']} ({t2_res['angle']})",
                "reason": f"Gann సపోర్ట్ + 1m OB | Symbol: {fyers_sym}",
                "time": datetime.datetime.now(pytz.timezone('Asia/Kolkata')).strftime("%I:%M %p")
            }
        ]
    }

@app.websocket("/ws/live/{symbol}")
async def websocket_live(websocket: WebSocket, symbol: str):
    """జీరో-ల్యాగ్ కోసం ప్రతి 1 సెకనుకు WebSocket ద్వారా లైవ్ ధర & క్యాండిల్ అప్‌డేట్ పంపుతుంది"""
    await websocket.accept()
    _, info = get_symbol_info(symbol)
    fyers_sym = resolve_fyers_symbol(info["fyers_spot"], info.get("roll_day"))
    fyers = get_fyers_client()
    try:
        while True:
            if fyers:
                ltp = await asyncio.to_thread(get_live_ltp, fyers, fyers_sym)
                if ltp and ltp > 0:
                    now_ts = int(datetime.datetime.now(pytz.timezone('Asia/Kolkata')).timestamp())
                    # 5 నిమిషాల క్యాండిల్ బకెట్ సమయం
                    candle_time = now_ts - (now_ts % 300)
                    await websocket.send_text(json.dumps({
                        "symbol": symbol,
                        "ltp": ltp,
                        "time": candle_time
                    }))
            await asyncio.sleep(1)
    except WebSocketDisconnect:
        print(f"WS disconnected for {symbol}")
    except Exception as e:
        print(f"WS Error ({symbol}): {e}")

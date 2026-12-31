import asyncio
import datetime as dt
import math
import os
import time
from contextlib import asynccontextmanager

import pytz
import requests
from fastapi import FastAPI, HTTPException
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse
from fyers_apiv3 import fyersModel

from config import *
from token_manager import router as token_router, get_active_token
IST = pytz.timezone("Asia/Kolkata")
SYMBOLS = {k: v for group in WATCHLIST.values() for k, v in group.items()}
LAST_PRICE, LAST_ALERTS, SIGNALS, CACHE, QUOTES = {}, {}, [], {}, {}
BASE_DIR = os.path.dirname(os.path.abspath(__file__))

_cid = (FYERS_CLIENT_ID or "").strip()
_tok = (FYERS_ACCESS_TOKEN or "").strip()
fyers = (fyersModel.FyersModel(client_id=_cid, token=_tok,
                               is_async=False, log_path="")
         if _cid and _tok else None)

def now_ist():
    return dt.datetime.now(IST)

def fyers_symbol(info):
    d = now_ist().date()
    if info["roll_day"] and d.day > info["roll_day"]:
        d = d.replace(day=1) + dt.timedelta(days=32)
    return info["fyers_spot"].format(yy=d.strftime("%y"), mon=d.strftime("%b").upper())

def is_open(info):
    n = now_ist()
    if n.weekday() >= 5 or n.date().isoformat() in HOLIDAYS:
        return False
    start, end = info["hours"]
    return start <= n.strftime("%H:%M") <= end

def gann_levels(price, step, angles):
    root = math.sqrt(price)
    out = {"support": [], "resistance": []}
    for a in angles:
        f = a / 180 * step
        out["resistance"].append({"angle": f"{a}°", "price": round((root + f) ** 2, 2)})
        if root > f:
            out["support"].append({"angle": f"{a}°", "price": round((root - f) ** 2, 2)})
    return out
def _get_active_token():
    return (FYERS_ACCESS_TOKEN or "").strip()
def call(method, data):
    global fyers
    _cid = (FYERS_CLIENT_ID or "").strip()
    _tok = _get_active_token()
    if not (_cid and _tok):
        raise RuntimeError("FYERS టోకెన్ సెట్ చేయలేదు (/token చేసి పెట్టండి)")
    fyers = fyersModel.FyersModel(client_id=_cid, token=_tok, is_async=False, log_path="")
    res = getattr(fyers, method)(data=data)
    if res.get("s") != "ok":
        raise RuntimeError(f"FYERS {method}: {res.get('message', 'error')}")
    return res

def get_quotes(symbols):
    res = call("quotes", {"symbols": ",".join(symbols)})
    return {d["n"]: d["v"] for d in res["d"] if d.get("v", {}).get("lp")}

def get_quote(fsym):
    """2 సెకన్ల cache: ఎంతమంది చూసినా FYERSకు ఒకే request. పాత ధర ఎప్పుడూ చూపదు."""
    hit = QUOTES.get(fsym)
    if hit and time.time() - hit[0] < 2:
        return hit[1]
    q = get_quotes([fsym]).get(fsym)
    if not q:
        raise RuntimeError(f"{fsym} ధర దొరకలేదు")
    QUOTES[fsym] = (time.time(), q)
    return q

def day_stats(candles):
    """చివరి రోజు VWAP (volume ఉంటేనే), దాని ముందు ట్రేడింగ్ రోజు PDH/PDL."""
    days = {}
    for c in candles:
        days.setdefault(dt.datetime.fromtimestamp(c[0], IST).date(), []).append(c)
    order = sorted(days)
    today = days[order[-1]] if order else []
    prev = days[order[-2]] if len(order) > 1 else []
    vol = sum(c[5] for c in today)
    return {"vwap": round(sum((c[2] + c[3] + c[4]) / 3 * c[5] for c in today) / vol, 2) if vol else None,
            "pdh": max((c[2] for c in prev), default=None),
            "pdl": min((c[3] for c in prev), default=None)}

def send_telegram(text):
    if not (TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID):
        print("[Telegram లేదు]", text)
        return
    try:
        requests.post(f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage",
                      json={"chat_id": TELEGRAM_CHAT_ID, "text": text}, timeout=10).raise_for_status()
    except requests.RequestException as e:
        print("Telegram Error:", type(e).__name__)

def scan():
    """స్పాట్ ధర Gann లెవెల్ దాటినప్పుడు అలర్ట్ (ఇది BUY సిఫార్సు కాదు)."""
    active = {fyers_symbol(i): (k, i) for k, i in SYMBOLS.items() if is_open(i)}
    if not active:
        return
    for fsym, q in get_quotes(active).items():
        key, info = active[fsym]
        price, base = q["lp"], q.get("prev_close_price")
        last = LAST_PRICE.get(key)
        if not base or last is None or last[0] != now_ist().date():
            LAST_PRICE[key] = (now_ist().date(), price)
            continue
        LAST_PRICE[key] = (now_ist().date(), price)
        levels = gann_levels(base, info["gann_spot_step"], GANN_SPOT_ANGLES)
        for side, items in levels.items():
            for lvl in items:
                p = lvl["price"]
                up = side == "resistance" and last[1] < p <= price
                down = side == "support" and last[1] > p >= price
                tag = (key, side, lvl["angle"])
                if (up or down) and time.time() - LAST_ALERTS.get(tag, 0) >= ALERT_COOLDOWN_MINUTES * 60:
                    LAST_ALERTS[tag] = time.time()
                    text = (f"{info['name']}: {price} — Gann {lvl['angle']} {p} "
                            + ("పైకి దాటింది" if up else "కిందికి దాటింది"))
                    SIGNALS.insert(0, {"symbol": key, "up": up, "text": text,
                                       "time": now_ist().strftime("%d-%m %I:%M %p")})
                    del SIGNALS[30:]
                    send_telegram(text)

async def scanner():
    while True:
        try:
            if fyers:
                await asyncio.to_thread(scan)
        except Exception as e:
            print("Scanner Error:", e)
        await asyncio.sleep(SCAN_INTERVAL_SECONDS)

@asynccontextmanager
async def lifespan(app):
    task = asyncio.create_task(scanner())
    yield
    task.cancel()

app = FastAPI(title="Annapurna Trading Pro", lifespan=lifespan)
app.include_router(token_router)
app.add_middleware(GZipMiddleware, minimum_size=1000)

def rsi_series(closes, n=14):
    if len(closes) <= n:
        return []
    diffs = [b - a for a, b in zip(closes, closes[1:])]
    gain = sum(max(d, 0) for d in diffs[:n]) / n
    loss = sum(max(-d, 0) for d in diffs[:n]) / n
    out = []
    for d in [None] + diffs[n:]:
        if d is not None:
            gain = (gain * (n - 1) + max(d, 0)) / n
            loss = (loss * (n - 1) + max(-d, 0)) / n
        out.append(100 - 100 / (1 + gain / loss) if loss else 100.0)
    return out

def build(key, info):
    fsym = fyers_symbol(info)
    quote = get_quote(fsym)
    today = now_ist().date()
    candles = call("history", {"symbol": fsym, "resolution": "1", "date_format": "1",
                               "range_from": str(today - dt.timedelta(days=5)),
                               "range_to": str(today), "cont_flag": "1"})["candles"]
    rsi = rsi_series([c[4] for c in candles])
    ema = None
    for r in rsi:
        ema = r if ema is None else ema + (r - ema) * 2 / 15
    chain, pcr, opt = [], None, None
    try:
        raw = call("optionchain", {"symbol": fsym, "strikecount": 10, "timestamp": ""})["data"]["optionsChain"]
        rows = {}
        for o in raw:
            side = o.get("option_type")
            if side in ("CE", "PE"):
                rows.setdefault(o["strike_price"], {})[side] = o
        chain = [{"strike": s, "ce_oi": r.get("CE", {}).get("oi", 0), "pe_oi": r.get("PE", {}).get("oi", 0),
                  "ce_chg": r.get("CE", {}).get("oich", 0), "pe_chg": r.get("PE", {}).get("oich", 0)}
                 for s, r in sorted(rows.items())]
        ce_total = sum(r["ce_oi"] for r in chain)
        pcr = round(sum(r["pe_oi"] for r in chain) / ce_total, 2) if ce_total else None
        if rows:
            atm = min(rows, key=lambda s: abs(s - quote["lp"]))
            ltp = rows[atm].get("CE", {}).get("ltp")
            if ltp:
                opt = {"strike": atm, "ltp": ltp,
                       "levels": gann_levels(ltp, info["gann_opt_step"], GANN_OPTION_ANGLES)}
    except Exception as e:
        print("Option chain:", e)
    base = quote.get("prev_close_price") or quote["lp"]
    return {"symbol": key, "name": info["name"], "ltp": quote["lp"], "candles": candles[-750:], **day_stats(candles),
            "rsi": round(rsi[-1], 1) if rsi else None, "rsi_ema": round(ema, 1) if ema else None,
            "pcr": pcr, "gann": gann_levels(base, info["gann_spot_step"], GANN_SPOT_ANGLES),
            "option": opt, "chain": chain, "open": is_open(info),
            "updated": now_ist().strftime("%I:%M:%S %p")}

@app.get("/")
def home():
    return FileResponse(os.path.join(BASE_DIR, "index.html"))

@app.get("/academy")
def academy():
    path = os.path.join(BASE_DIR, "gann_academy.html")
    if not os.path.exists(path):
        raise HTTPException(404, "gann_academy.html లేదు")
    return FileResponse(path)

@app.get("/api/quote")
def live_quote(symbol: str = "NIFTY"):
    info = SYMBOLS.get(symbol)
    if not info:
        raise HTTPException(404, "తెలియని సింబల్")
    try:
        ltp = get_quote(fyers_symbol(info))["lp"]
    except Exception as e:
        raise HTTPException(503, str(e))
    now = int(time.time())
    return {"ltp": ltp, "time": now - now % 60, "open": is_open(info)}

@app.get("/health")
def health():
    return {"status": "alive", "fyers_configured": bool(fyers)}

@app.get("/api/dashboard")
def dashboard(symbol: str = "NIFTY"):
    info = SYMBOLS.get(symbol)
    if not info:
        raise HTTPException(404, "తెలియని సింబల్")
    cached = CACHE.get(symbol)
    if not cached or time.time() - cached[0] > 10:
        try:
            cached = CACHE[symbol] = (time.time(), build(symbol, info))
        except Exception as e:
            raise HTTPException(503, str(e))
    return {**cached[1], "signals": [s for s in SIGNALS if s["symbol"] == symbol]}

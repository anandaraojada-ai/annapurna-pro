import os

# strike_step విలువలను ఎక్స్ఛేంజ్ ఆప్షన్ చైన్‌తో ఒకసారి సరిచూడండి
def _item(name, symbol, step, sl, gann=1.0, hours=("09:15", "15:45"), roll_day=None):
    return {
        "name": name,
        "fyers_spot": symbol,
        "strike_step": step,
        "sl_points": sl,
        "gann_spot_step": gann,
        "gann_opt_step": 1.0,
        "hours": hours,
        "roll_day": roll_day
    }

# MCX: రాత్రి సమయం సీజన్ బట్టి 23:30 లేదా 23:55. roll_day తర్వాత వచ్చే నెల కాంట్రాక్ట్ తీసుకుంటుంది
MCX_HOURS = ("09:00", "23:55")

WATCHLIST = {
    "Indexes": {
        "NIFTY": _item("NIFTY 50", "NSE:NIFTY50-INDEX", 50, (10, 15)),
        "BANKNIFTY": _item("BANK NIFTY", "NSE:NIFTYBANK-INDEX", 100, (20, 30)),
        "SENSEX": _item("SENSEX", "BSE:SENSEX-INDEX", 100, (20, 30), gann=0.5),
    },
    "MCX": {
        "CRUDEOIL": _item("CRUDE OIL", "MCX:CRUDEOIL{yy}{mon}FUT", 50, (15, 25), hours=MCX_HOURS, roll_day=17),
        "NATURALGAS": _item("NATURAL GAS", "MCX:NATURALGAS{yy}{mon}FUT", 5, (3, 5), hours=MCX_HOURS, roll_day=23),
    },
    "Stocks": {
        "RELIANCE": _item("RELIANCE", "NSE:RELIANCE-EQ", 10, (10, 15), hours=("09:15", "15:40")),
    },
}

GANN_SPOT_ANGLES = [90, 180, 270, 360]
GANN_OPTION_ANGLES = [90, 180, 270, 360, 540, 720, 900, 1080]

# Render Environment Variables నుండి వస్తాయి (కోడ్‌లో ఎప్పుడూ రాయకండి)
FYERS_CLIENT_ID = os.getenv("FYERS_CLIENT_ID", "")
FYERS_ACCESS_TOKEN = os.getenv("FYERS_ACCESS_TOKEN", "")
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")

# సెలవు రోజులు, ఉదా: "2027-01-26,2027-03-10"
HOLIDAYS = [d.strip() for d in os.getenv("HOLIDAYS", "").split(",") if d.strip()]

SCAN_INTERVAL_SECONDS = 60
ALERT_COOLDOWN_MINUTES = 15

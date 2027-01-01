import hashlib
import json
import os
import requests
from fastapi import APIRouter, Form, HTTPException
from fastapi.responses import HTMLResponse

router = APIRouter()
TOKEN_FILE = "fyers_tokens.json"

def _get_app_id_hash():
    client_id = os.getenv("FYERS_CLIENT_ID", "").strip()
    secret = os.getenv("FYERS_APP_SECRET", "").strip()
    if not (client_id and secret):
        return ""
    raw = f"{client_id}:{secret}"
    return hashlib.sha256(raw.encode()).hexdigest()

def load_tokens():
    if os.path.exists(TOKEN_FILE):
        try:
            with open(TOKEN_FILE, "r") as f:
                return json.load(f)
        except Exception:
            pass
    return {
        "access_token": os.getenv("FYERS_ACCESS_TOKEN", "").strip(),
        "refresh_token": os.getenv("FYERS_REFRESH_TOKEN", "").strip(),
    }

def save_tokens(access_token: str, refresh_token: str = ""):
    data = {
        "access_token": access_token.strip(),
        "refresh_token": refresh_token.strip(),
    }
    with open(TOKEN_FILE, "w") as f:
        json.dump(data, f)
    return data

def auto_refresh_access_token():
    tokens = load_tokens()
    refresh_tok = tokens.get("refresh_token", "").strip()
    pin = os.getenv("FYERS_PIN", "").strip()
    app_id_hash = _get_app_id_hash()

    if not (refresh_tok and pin and app_id_hash):
        return ""

    url = "https://api-t1.fyers.in/api/v3/validate-refresh-token"
    payload = {
        "grant_type": "refresh_token",
        "appIdHash": app_id_hash,
        "refresh_token": refresh_tok,
        "pin": pin,
    }
    try:
        res = requests.post(url, json=payload, timeout=10).json()
        if res.get("s") == "ok" and res.get("access_token"):
            new_access = res["access_token"]
            save_tokens(new_access, refresh_tok)
            return new_access
    except Exception:
        pass
    return ""

def get_active_token():
    return load_tokens().get("access_token", "").strip()

@router.get("/token", response_class=HTMLResponse)
async def token_page():
    tokens = load_tokens()
    has_access = bool(tokens.get("access_token"))
    has_refresh = bool(tokens.get("refresh_token"))
    status_color = "#22c55e" if has_access else "#ef4444"
    status_text = "టోకెన్ సేవ్ అయి ఉంది" if has_access else "టోకెన్ లేదు — దయచేసి అప్‌డేట్ చేయండి"

    return f"""
    <!DOCTYPE html>
    <html lang="te">
    <head>
      <meta charset="UTF-8">
      <meta name="viewport" content="width=device-width, initial-scale=1.0">
      <title>FYERS టోకెన్ మేనేజర్</title>
      <style>
        body {{ font-family: sans-serif; background: #0f172a; color: #f8fafc; padding: 20px; max-width: 500px; margin: auto; }}
        .card {{ background: #1e293b; padding: 20px; border-radius: 12px; border: 1px solid #334155; }}
        h2 {{ color: #facc15; margin-top: 0; }}
        label {{ display: block; margin-top: 14px; font-weight: bold; font-size: 14px; }}
        input, textarea {{ width: 100%; padding: 10px; margin-top: 6px; border-radius: 8px; border: 1px solid #475569; background: #0f172a; color: #fff; box-sizing: border-box; }}
        button {{ width: 100%; margin-top: 18px; padding: 12px; background: #f59e0b; color: #000; font-weight: bold; border: none; border-radius: 8px; font-size: 16px; cursor: pointer; }}
        .status {{ padding: 10px; border-radius: 8px; background: #0f172a; border-left: 4px solid {status_color}; margin-bottom: 15px; font-size: 14px; }}
        a {{ color: #38bdf8; display: inline-block; margin-top: 16px; text-decoration: none; }}
      </style>
    </head>
    <body>
      <div class="card">
        <h2>🔑 FYERS టోకెన్ అప్‌డేట్ (15 రోజులు)</h2>
        <div class="status">
          స్టేటస్: <b>{status_text}</b><br>
          Refresh Token: {"✅ ఉంది (ఆటో-రిఫ్రెష్ రెడీ)" if has_refresh else "❌ లేదు"}
        </div>
        <form method="post" action="/token/save">
          <label>మీ 4-అంకెల PIN:</label>
          <input type="password" name="pin" placeholder="ఉదా: 1234" required />

          <label>కొత్త ACCESS TOKEN:</label>
          <textarea name="access_token" rows="3" placeholder="eyJhbGciOi..." required></textarea>

          <label>REFRESH TOKEN (15 రోజుల వాలిడిటీ):</label>
          <textarea name="refresh_token" rows="3" placeholder="eyJhbGciOi..."></textarea>

          <button type="submit">సేవ్ చేసి లైవ్ చేయండి</button>
        </form>
        <a href="/">← తిరిగి చార్ట్‌కు వెళ్లండి</a>
      </div>
    </body>
    </html>
    """

@router.post("/token/save", response_class=HTMLResponse)
async def save_token_route(
    pin: str = Form(...),
    access_token: str = Form(...),
    refresh_token: str = Form("")
):
    expected_pin = os.getenv("FYERS_PIN", "").strip()
    if expected_pin and pin.strip() != expected_pin:
        raise HTTPException(status_code=403, detail="తప్పు PIN!")

    save_tokens(access_token, refresh_token)
    return """
    <html>
      <body style="font-family:sans-serif;background:#0f172a;color:#22c55e;text-align:center;padding:40px;">
        <h2>✅ కొత్త టోకెన్ సేవ్ అయింది!</h2>
        <p style="color:#f8fafc;">ఇకపై 15 రోజుల పాటు ఆటోమేటిక్‌గా రిఫ్రెష్ అవుతుంది.</p>
        <a href="/" style="color:#38bdf8;font-size:18px;">← చార్ట్ ఓపెన్ చేయండి</a>
      </body>
    </html>
    """

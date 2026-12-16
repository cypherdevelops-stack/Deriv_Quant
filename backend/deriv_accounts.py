"""Read-only Deriv account handshake and at-rest credential encryption."""

import base64
import hashlib
import hmac
import json
from urllib.parse import urlencode

import websockets
from cryptography.fernet import Fernet

from backend.config import settings


def _fernet() -> Fernet:
    secret = settings.session_secret
    if len(secret) < 32:
        raise RuntimeError("SESSION_SECRET must contain at least 32 characters to encrypt account tokens")
    key = base64.urlsafe_b64encode(hmac.new(secret.encode(), b"deriv-account-token-encryption", hashlib.sha256).digest())
    return Fernet(key)


def encrypt_token(token: str) -> str:
    return _fernet().encrypt(token.encode()).decode()


def decrypt_token(ciphertext: str) -> str:
    return _fernet().decrypt(ciphertext.encode()).decode()


async def _request(ws, payload: dict, expected: str, timeout: float = 15) -> dict:
    await ws.send(json.dumps(payload))
    while True:
        message = json.loads(await __import__("asyncio").wait_for(ws.recv(), timeout=timeout))
        if message.get("error"):
            error = message["error"]
            raise ValueError(error.get("message", "Deriv rejected the account handshake"))
        if expected in message:
            return message


async def handshake(token: str) -> dict:
    token = token.strip()
    if not token or len(token) > 4096:
        raise ValueError("Enter a valid Deriv API token")
    base_url = getattr(settings, "deriv_account_ws_url", "wss://ws.derivws.com/websockets/v3")
    separator = "&" if "?" in base_url else "?"
    url = f"{base_url}{separator}{urlencode({'app_id': settings.deriv_app_id})}"
    async with websockets.connect(url, open_timeout=15, close_timeout=5, ping_interval=20, ping_timeout=20) as ws:
        authorized = await _request(ws, {"authorize": token}, "authorize")
        auth = authorized["authorize"]
        login_id = str(auth.get("loginid", ""))
        if not login_id:
            raise ValueError("Deriv authorization did not return an account ID")
        balance_response = await _request(ws, {"balance": 1}, "balance")
        balance_data = balance_response.get("balance", {})
        account_type = "demo" if auth.get("is_virtual") else "real"
        status = "authorized"
        try:
            account_status_response = await _request(ws, {"get_account_status": 1}, "get_account_status", timeout=10)
            status_data = account_status_response.get("get_account_status", {})
            if isinstance(status_data, dict):
                statuses = status_data.get("status", [])
                if statuses:
                    status = ",".join(str(item) for item in statuses)
        except Exception:
            # Some account tokens cannot read optional status flags; authorize and balance already succeeded.
            pass
        return {
            "login_id": login_id,
            "account_type": account_type,
            "currency": str(balance_data.get("currency") or auth.get("currency") or ""),
            "balance": float(balance_data.get("balance", auth.get("balance", 0)) or 0),
            "country": str(auth.get("country", "")),
            "landing_company_name": str(auth.get("landing_company_name", "")),
            "account_status": status,
        }

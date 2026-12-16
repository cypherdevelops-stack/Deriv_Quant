from contextlib import asynccontextmanager
from pathlib import Path
import logging
import hashlib
import hmac
import secrets
import time

from fastapi import FastAPI, WebSocket, WebSocketDisconnect, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ConfigDict

from backend.config import settings
from backend.database import Database
from backend.runtime import Runtime
from backend.services import EventHub
from backend.strategies import STRATEGY_INFO

BASE_DIR = Path(__file__).resolve().parent.parent
FRONTEND_DIR = BASE_DIR / "frontend"
logging.basicConfig(level=getattr(logging, settings.log_level.upper(), logging.INFO), format="%(asctime)s %(levelname)s %(name)s %(message)s")
logger = logging.getLogger("deriv_quant")


@asynccontextmanager
async def lifespan(app: FastAPI):
    if settings.app_host not in ("127.0.0.1", "localhost", "::1"):
        if not settings.app_password or len(settings.app_password) < 14:
            raise RuntimeError("Remote binding requires APP_PASSWORD with at least 14 characters. Set APP_PASSWORD before hosting.")
        if not settings.session_secret or len(settings.session_secret) < 32:
            raise RuntimeError("Remote binding requires SESSION_SECRET with at least 32 characters.")
    db = Database(settings.database_path)
    await db.initialize()
    hub = EventHub()
    runtime = Runtime(db, hub, settings)
    app.state.db, app.state.event_hub, app.state.runtime = db, hub, runtime
    await runtime.start()
    logger.info("Deriv Quant started. Real trading is not implemented or enabled.")
    try:
        yield
    finally:
        await runtime.stop()
        await db.close()
        logger.info("Deriv Quant stopped.")


app = FastAPI(title="Deriv Quant", description="Synthetic indices market monitor, strategy signals and paper simulator. Real-money order placement is not implemented.", version="0.2.0", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=FRONTEND_DIR / "static"), name="static")


def _session_value(username: str, expiry: int) -> str:
    secret = settings.session_secret or "local-development-session-secret-change-this"
    payload = f"{username}:{expiry}"
    signature = hmac.new(secret.encode(), payload.encode(), hashlib.sha256).hexdigest()
    return f"{payload}:{signature}"


def _valid_session(value: str | None) -> bool:
    if not settings.app_password:
        return True
    if not value:
        return False
    try:
        username, expiry_text, signature = value.split(":", 2)
        expiry = int(expiry_text)
        if username != settings.app_username or expiry < int(time.time()):
            return False
        expected = _session_value(username, expiry).rsplit(":", 1)[1]
        return hmac.compare_digest(signature, expected)
    except (ValueError, TypeError):
        return False


@app.middleware("http")
async def protect_api(request: Request, call_next):
    path = request.url.path
    public_paths = {"/api/health", "/api/auth/login"}
    if settings.app_password and path.startswith("/api/") and path not in public_paths:
        if not _valid_session(request.cookies.get("dq_session")):
            return JSONResponse({"detail": "Authentication required"}, status_code=401)
    return await call_next(request)


class LoginRequest(BaseModel):
    username: str
    password: str


class SettingsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    selected_symbols: list[str] | None = None
    enabled_strategies: list[str] | None = None
    paper_enabled: bool | None = None
    auto_paper: bool | None = None
    stake: float | None = Field(default=None, gt=0, le=100)
    payout_rate: float | None = Field(default=None, ge=0.1, le=0.95)
    duration_ticks: int | None = Field(default=None, ge=5, le=1000)
    max_open_positions: int | None = Field(default=None, ge=1, le=20)
    daily_loss_limit: float | None = Field(default=None, gt=0, le=10000)


class PaperOpen(BaseModel):
    signal_id: int = Field(gt=0)


class PaperReset(BaseModel):
    balance: float = Field(default=1000, ge=10, le=1000000)


class BacktestRequest(BaseModel):
    symbol: str = Field(min_length=2, max_length=30, pattern=r"^[A-Za-z0-9_]+$")
    strategy: str
    count: int = Field(default=3000, ge=100, le=10000)


def runtime():
    return app.state.runtime


@app.get("/", response_class=HTMLResponse)
async def index():
    return (FRONTEND_DIR / "index.html").read_text(encoding="utf-8")


@app.post("/api/auth/login")
async def login(payload: LoginRequest):
    if not settings.app_password:
        return {"ok": True, "auth_required": False}
    user_ok = secrets.compare_digest(payload.username, settings.app_username)
    pass_ok = secrets.compare_digest(payload.password, settings.app_password)
    if not (user_ok and pass_ok):
        raise HTTPException(status_code=401, detail="Incorrect username or password")
    expiry = int(time.time()) + 12 * 60 * 60
    response = JSONResponse({"ok": True, "auth_required": True})
    response.set_cookie("dq_session", _session_value(settings.app_username, expiry), httponly=True,
                        secure=settings.cookie_secure, samesite="strict", max_age=12 * 60 * 60, path="/")
    return response


@app.post("/api/auth/logout")
async def logout():
    response = JSONResponse({"ok": True})
    response.delete_cookie("dq_session", path="/")
    return response


@app.get("/api/health")
async def health():
    return {"status": "ok", "application": "deriv-quant", "version": "0.2.0", "real_trading_enabled": False}


@app.get("/api/status")
async def status():
    return await runtime().status()


@app.get("/api/markets")
async def markets():
    return runtime().market_data.markets()


@app.get("/api/symbols")
async def symbols():
    return runtime().market_data.available_symbols


@app.get("/api/markets/{symbol}/history")
async def market_history(symbol: str, limit: int = 250):
    if limit < 10 or limit > 2500:
        raise HTTPException(status_code=400, detail="limit must be between 10 and 2500")
    if symbol not in runtime().config["selected_symbols"]:
        raise HTTPException(status_code=404, detail="Symbol is not selected")
    return runtime().market_data.history(symbol)[-limit:]


@app.get("/api/signals")
async def signals(limit: int = 100):
    if limit < 1 or limit > 500:
        raise HTTPException(status_code=400, detail="limit must be between 1 and 500")
    return await app.state.db.recent_signals(limit)


@app.get("/api/paper-trades")
async def paper_trades(limit: int = 100):
    if limit < 1 or limit > 500:
        raise HTTPException(status_code=400, detail="limit must be between 1 and 500")
    return await app.state.db.recent_paper_trades(limit)


@app.get("/api/events")
async def events(limit: int = 100):
    if limit < 1 or limit > 500:
        raise HTTPException(status_code=400, detail="limit must be between 1 and 500")
    return await app.state.db.recent_events(limit)


@app.get("/api/settings")
async def get_settings():
    return runtime().config


@app.put("/api/settings")
async def update_settings(payload: SettingsUpdate):
    values = payload.model_dump(exclude_unset=True, exclude_none=True)
    if "selected_symbols" in values:
        symbols = list(dict.fromkeys(values["selected_symbols"]))
        if not symbols or len(symbols) > 15:
            raise HTTPException(status_code=400, detail="Select between 1 and 15 symbols")
        known = {s.get("symbol") for s in runtime().market_data.available_symbols}
        if known and any(symbol not in known for symbol in symbols):
            raise HTTPException(status_code=400, detail="One or more symbols are not in the current synthetic symbol list")
        values["selected_symbols"] = symbols
    if "enabled_strategies" in values:
        if not values["enabled_strategies"] or any(s not in STRATEGY_INFO for s in values["enabled_strategies"]):
            raise HTTPException(status_code=400, detail="Enable at least one supported strategy")
        values["enabled_strategies"] = list(dict.fromkeys(values["enabled_strategies"]))
    if values.get("auto_paper") is True and values.get("paper_enabled", runtime().config["paper_enabled"]) is False:
        raise HTTPException(status_code=400, detail="Enable the paper simulator before enabling auto-paper mode")
    return await runtime().update_config(values)


@app.post("/api/system/pause")
async def pause_system():
    runtime().paused = True
    await runtime().log_event("system", {"message": "Strategies paused; market data continues"})
    return {"ok": True, "message": "Strategies paused. Existing paper positions continue to settle."}


@app.post("/api/system/resume")
async def resume_system():
    if runtime().emergency_stop:
        raise HTTPException(status_code=409, detail="Emergency stop is engaged. Restart the application to clear it.")
    runtime().paused = False
    await runtime().log_event("system", {"message": "Strategy monitoring resumed"})
    return {"ok": True, "message": "Strategy monitoring resumed. Real trading remains unavailable."}


@app.post("/api/system/emergency-stop")
async def emergency_stop():
    runtime().emergency_stop = True
    runtime().paused = True
    runtime().config["auto_paper"] = False
    await app.state.db.set_setting("runtime_config", runtime().config)
    await runtime().log_event("system", {"message": "Emergency stop engaged: new signals and new paper entries halted"})
    return {"ok": True, "message": "Emergency stop engaged. New signals and paper entries are halted; existing simulated positions still settle."}


@app.post("/api/paper/open")
async def open_paper(payload: PaperOpen):
    try:
        return await runtime().open_paper_trade(payload.signal_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/paper/reset")
async def reset_paper(payload: PaperReset):
    try:
        await runtime().reset_paper_account(payload.balance)
        return {"ok": True, "balance": payload.balance}
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))


@app.post("/api/backtest")
async def backtest(payload: BacktestRequest):
    try:
        return await runtime().backtest(payload.symbol, payload.strategy, payload.count)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        logger.exception("Backtest failed")
        raise HTTPException(status_code=502, detail=f"Could not retrieve/evaluate Deriv history: {exc}")


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    if settings.app_password and not _valid_session(websocket.cookies.get("dq_session")):
        await websocket.close(code=4401, reason="Authentication required")
        return
    await websocket.accept()
    hub: EventHub = app.state.event_hub
    queue = await hub.subscribe()
    try:
        await websocket.send_json({"type": "snapshot", "data": await runtime().status()})
        while True:
            event = await queue.get()
            await websocket.send_json(event)
    except WebSocketDisconnect:
        pass
    finally:
        await hub.unsubscribe(queue)

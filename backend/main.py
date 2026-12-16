from contextlib import asynccontextmanager
from pathlib import Path
import logging
import asyncio
import hashlib
import hmac
import secrets
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

from fastapi import FastAPI, WebSocket, WebSocketDisconnect, HTTPException, Request, Depends, Response
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ConfigDict
from sqlalchemy import select, func

from backend.config import settings
from backend.database import Database
from backend.runtime import Runtime
from backend.services import EventHub
from backend.strategies import STRATEGY_INFO
from backend.models import User, SystemEvent, DerivAccount
from backend.auth import hash_password, verify_password, session_value, valid_session, get_current_user, require_admin, public_profile, reset_token_hash
from backend.deriv_accounts import handshake as deriv_handshake, encrypt_token, decrypt_token
from backend.email_utils import EmailDeliveryError, send_email

BASE_DIR = Path(__file__).resolve().parent.parent
FRONTEND_DIR = BASE_DIR / "frontend"
logging.basicConfig(level=getattr(logging, settings.log_level.upper(), logging.INFO), format="%(asctime)s %(levelname)s %(name)s %(message)s")
logger = logging.getLogger("deriv_quant")


@asynccontextmanager
async def lifespan(app: FastAPI):
    if settings.app_host not in ("127.0.0.1", "localhost", "::1"):
        if not settings.session_secret or len(settings.session_secret) < 32:
            raise RuntimeError("Remote binding requires SESSION_SECRET with at least 32 characters.")
    database_url = settings.database_url or f"sqlite+aiosqlite:///{settings.database_path}"
    db = Database(settings.database_path, database_url)
    await db.initialize()
    async with db.sessionmaker() as session:
        username = settings.bootstrap_admin_username
        email = settings.bootstrap_admin_email.lower()
        bootstrap_user = await session.scalar(select(User).where(User.username == username))
        if bootstrap_user is None:
            email_owner = await session.scalar(select(User).where(User.email == email))
            if email_owner is not None:
                raise RuntimeError(f"Bootstrap admin email {email} already belongs to username {email_owner.username!r}")
            session.add(User(username=username, email=email, password_hash=hash_password(settings.bootstrap_admin_password), role="admin", is_active=True, must_change_password=True))
            await session.commit()
            logger.warning("Seeded bootstrap administrator %s. Change its temporary password immediately after login.", username)
        else:
            bootstrap_user.role = "admin"
            bootstrap_user.is_active = True
            await session.commit()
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
    return session_value(username, expiry, secret)


def _valid_session(value: str | None) -> bool:
    secret = settings.session_secret or "local-development-session-secret-change-this"
    return valid_session(value, secret) is not None


@app.middleware("http")
async def protect_api(request: Request, call_next):
    path = request.url.path
    public_paths = {"/api/health", "/api/auth/login", "/api/auth/signup", "/api/auth/logout", "/api/auth/forgot-password", "/api/auth/reset-password", "/api/auth/activate"}
    if path.startswith("/api/") and path not in public_paths:
        cookie = request.cookies.get("dq_session")
        username = valid_session(cookie, settings.session_secret or "local-development-session-secret-change-this")
        if not username:
            return JSONResponse({"detail": "Authentication required"}, status_code=401)
        db = getattr(request.app.state, "db", None)
        if db:
            async with db.sessionmaker() as session:
                user = await session.scalar(select(User).where(User.username == username))
                if not user or not user.is_active:
                    return JSONResponse({"detail": "Authentication required"}, status_code=401)
                if user.must_change_password and path not in {"/api/auth/me", "/api/auth/change-password"}:
                    return JSONResponse({"detail": "Change the temporary password before continuing"}, status_code=403)
    return await call_next(request)


class LoginRequest(BaseModel):
    username: str | None = None
    username_or_email: str | None = None
    password: str


class SignupRequest(BaseModel):
    username: str = Field(min_length=3, max_length=64)
    email: str = Field(min_length=3, max_length=255)
    password: str = Field(min_length=8, max_length=128)


class ForgotRequest(BaseModel):
    email: str


class ResetRequest(BaseModel):
    token: str
    new_password: str = Field(min_length=8, max_length=128)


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


class AdminUserUpdate(BaseModel):
    is_active: bool | None = None
    role: str | None = None


class AdminPasswordReset(BaseModel):
    temporary_password: str = Field(min_length=8, max_length=128)


class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password: str = Field(min_length=8, max_length=128)


class DerivAccountOnboard(BaseModel):
    api_token: str = Field(min_length=8, max_length=4096)


def runtime():
    return app.state.runtime


@app.get("/")
async def index(request: Request):
    cookie = request.cookies.get("dq_session")
    username = valid_session(cookie, settings.session_secret or "local-development-session-secret-change-this")
    if not username:
        return RedirectResponse("/login", status_code=302)
    db = getattr(request.app.state, "db", None)
    if not db:
        return RedirectResponse("/login", status_code=302)
    async with db.sessionmaker() as session:
        user = await session.scalar(select(User).where(User.username == username))
        if user and user.is_active:
            return RedirectResponse("/dashboard", status_code=302)
        else:
            return RedirectResponse("/login", status_code=302)


@app.get("/login", response_class=HTMLResponse)
@app.get("/signup", response_class=HTMLResponse)
@app.get("/forgot-password", response_class=HTMLResponse)
async def auth_pages(request: Request):
    cookie = request.cookies.get("dq_session")
    username = valid_session(cookie, settings.session_secret or "local-development-session-secret-change-this")
    name = request.url.path.strip("/")
    if username and name != "forgot-password":
        return RedirectResponse("/dashboard", status_code=302)
    return (FRONTEND_DIR / f"{name}.html").read_text(encoding="utf-8")


def _email_action_url(request: Request, path: str, token: str) -> str:
    base_url = settings.public_base_url
    if not base_url:
        if settings.app_host not in ("127.0.0.1", "localhost", "::1"):
            raise EmailDeliveryError("Set PUBLIC_BASE_URL before sending account emails from a remote deployment.")
        base_url = str(request.base_url).rstrip("/")
    return f"{base_url}{path}?{urlencode({'token': token})}"


@app.get("/dashboard", response_class=HTMLResponse)
@app.get("/settings", response_class=HTMLResponse)
@app.get("/admin", response_class=HTMLResponse)
async def app_pages(request: Request):
    cookie = request.cookies.get("dq_session")
    username = valid_session(cookie, settings.session_secret or "local-development-session-secret-change-this")
    if not username:
        return RedirectResponse("/login", status_code=302)
    db = getattr(request.app.state, "db", None)
    if not db:
        return RedirectResponse("/login", status_code=302)
    async with db.sessionmaker() as session:
        user = await session.scalar(select(User).where(User.username == username))
        if not user or not user.is_active:
            return RedirectResponse("/login", status_code=302)
        if request.url.path == "/admin" and user.role != "admin":
            return RedirectResponse("/dashboard", status_code=302)
        if user.must_change_password and request.url.path != "/settings":
            return RedirectResponse("/settings", status_code=302)
    name = request.url.path.strip("/")
    return (FRONTEND_DIR / f"{name}.html").read_text(encoding="utf-8")


@app.post("/api/auth/signup")
async def signup(payload: SignupRequest, request: Request):
    db = app.state.db
    token = secrets.token_urlsafe(32)
    user_id = None
    async with db.sessionmaker() as session:
        existing = await session.scalar(select(User).where((User.username == payload.username) | (User.email == payload.email.lower())))
        if existing:
            raise HTTPException(status_code=409, detail="Username or email already in use")
        count = await session.scalar(select(func.count()).select_from(User))
        user = User(
            username=payload.username,
            email=payload.email.lower(),
            password_hash=hash_password(payload.password),
            role="admin" if count == 0 else "user",
            is_active=False,
            activation_token=reset_token_hash(token),
            activation_token_expires_at=datetime.now(timezone.utc) + timedelta(hours=24),
        )
        session.add(user); await session.commit(); await session.refresh(user)
        user_id = user.id
    try:
        activation_url = _email_action_url(request, "/api/auth/activate", token)
        await asyncio.to_thread(
            send_email,
            user.email,
            "Activate your Deriv Quant account",
            f"Hello {user.username},\n\nActivate your account using this link (valid for 24 hours):\n{activation_url}\n\nIf you did not create this account, you can ignore this email.",
        )
    except EmailDeliveryError as exc:
        logger.warning("Account activation email delivery failed: %s", exc)
        async with db.sessionmaker() as session:
            pending_user = await session.get(User, user_id)
            if pending_user and not pending_user.is_active:
                await session.delete(pending_user)
                await session.commit()
        raise HTTPException(status_code=503, detail="We could not send the activation email. Please try again later.") from exc
    return {"ok": True, "message": "Check your email for an account activation link."}


@app.post("/api/auth/login")
async def login(payload: LoginRequest):
    identifier = payload.username_or_email or payload.username
    if not identifier:
        raise HTTPException(status_code=422, detail="Username or email is required")
    db = app.state.db
    async with db.sessionmaker() as session:
        user = await session.scalar(select(User).where((User.username == identifier) | (User.email == identifier.lower())))
        if not user:
            if settings.app_password and settings.app_username and secrets.compare_digest(identifier, settings.app_username) and secrets.compare_digest(payload.password, settings.app_password):
                user = User(username=settings.app_username, email=settings.admin_email or "admin@localhost", password_hash=hash_password(payload.password), role="admin", is_active=True)
                session.add(user); await session.commit(); await session.refresh(user)
            else:
                raise HTTPException(status_code=401, detail="Incorrect username or password")
        if not user.is_active or not verify_password(payload.password, user.password_hash):
            raise HTTPException(status_code=401, detail="Incorrect username or password")
    expiry = int(time.time()) + 12 * 60 * 60
    response = JSONResponse(public_profile(user))
    response.set_cookie("dq_session", _session_value(user.username, expiry), httponly=True, secure=settings.cookie_secure, samesite="lax", max_age=12 * 60 * 60, path="/")
    return response


@app.post("/api/auth/logout")
async def logout():
    response = JSONResponse({"ok": True})
    response.delete_cookie("dq_session", path="/")
    return response


@app.get("/api/auth/me")
async def auth_me(user: User = Depends(get_current_user)):
    return public_profile(user)


@app.post("/api/auth/forgot-password")
async def forgot_password(payload: ForgotRequest, request: Request):
    db = app.state.db
    email_delivery = None
    async with db.sessionmaker() as session:
        user = await session.scalar(select(User).where(User.email == payload.email.lower()))
        if user and user.is_active:
            token = secrets.token_urlsafe(32)
            user.reset_token = reset_token_hash(token)
            user.reset_token_expires_at = datetime.now(timezone.utc) + timedelta(minutes=15)
            await session.commit()
            email_delivery = (user.email, token)
    if email_delivery:
        try:
            recipient, token = email_delivery
            reset_url = _email_action_url(request, "/forgot-password", token)
            await asyncio.to_thread(
                send_email,
                recipient,
                "Deriv Quant password reset",
                f"A password reset was requested for your Deriv Quant account.\n\nReset your password using this link (valid for 15 minutes):\n{reset_url}\n\nIf you did not request this, you can ignore this email.",
            )
        except EmailDeliveryError as exc:
            logger.warning("Password reset email delivery failed: %s", exc)
    return {"ok": True, "message": "If an account exists, password reset instructions have been sent."}


@app.get("/api/auth/activate")
async def activate_account(token: str):
    if not token:
        raise HTTPException(status_code=400, detail="Invalid or expired activation link")
    db = app.state.db
    async with db.sessionmaker() as session:
        user = await session.scalar(select(User).where(User.activation_token == reset_token_hash(token)))
        if not user or not user.activation_token_expires_at:
            raise HTTPException(status_code=400, detail="Invalid or expired activation link")
        expires = user.activation_token_expires_at
        if expires.tzinfo is None:
            expires = expires.replace(tzinfo=timezone.utc)
        if expires < datetime.now(timezone.utc):
            raise HTTPException(status_code=400, detail="Invalid or expired activation link")
        user.is_active = True
        user.activation_token = None
        user.activation_token_expires_at = None
        await session.commit()
    return RedirectResponse("/login?activated=1", status_code=303)


@app.post("/api/auth/reset-password")
async def reset_password(payload: ResetRequest):
    db = app.state.db
    digest = reset_token_hash(payload.token)
    async with db.sessionmaker() as session:
        user = await session.scalar(select(User).where(User.reset_token == digest))
        if not user or not user.reset_token_expires_at:
            raise HTTPException(status_code=400, detail="Invalid or expired reset token")
        expires = user.reset_token_expires_at
        if expires.tzinfo is None:
            expires = expires.replace(tzinfo=timezone.utc)
        if expires < datetime.now(timezone.utc):
            raise HTTPException(status_code=400, detail="Invalid or expired reset token")
        user.password_hash = hash_password(payload.new_password)
        user.must_change_password = False
        user.reset_token = None
        user.reset_token_expires_at = None
        await session.commit()
    return {"ok": True, "message": "Password updated"}


@app.get("/api/health")
async def health():
    feed = runtime().market_data.snapshot()
    db_ok = True
    try:
        async with app.state.db.sessionmaker() as session:
            await session.execute(select(1))
    except Exception:
        db_ok = False
    last_tick = runtime().market_data.last_tick_at
    age = None
    if last_tick:
        try:
            age = max(0.0, time.time() - datetime.fromisoformat(last_tick).timestamp())
        except Exception:
            age = None
    return {"status": "ok", "feed_connected": bool(feed["connected"]), "last_tick_age_seconds": age, "db_ok": db_ok}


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


@app.get("/api/admin/users")
async def admin_users(admin: User = Depends(require_admin)):
    async with app.state.db.sessionmaker() as session:
        users = (await session.scalars(select(User).order_by(User.id))).all()
        return [{"id": u.id, "username": u.username, "email": u.email, "role": u.role, "is_active": u.is_active, "created_at": u.created_at.isoformat()} for u in users]


@app.patch("/api/admin/users/{user_id}")
async def admin_update_user(user_id: int, payload: AdminUserUpdate, admin: User = Depends(require_admin)):
    async with app.state.db.sessionmaker() as session:
        user = await session.get(User, user_id)
        if not user:
            raise HTTPException(status_code=404, detail="User not found")
        if payload.role not in (None, "admin", "user"):
            raise HTTPException(status_code=422, detail="Invalid role")
        if user.id == admin.id and payload.is_active is False:
            raise HTTPException(status_code=409, detail="Cannot deactivate your own account")
        if payload.role is not None and payload.role != "admin" and user.role == "admin":
            admins = await session.scalar(select(func.count()).select_from(User).where(User.role == "admin", User.is_active == True))
            if admins <= 1:
                raise HTTPException(status_code=409, detail="Cannot remove the last administrator")
        user.is_active = payload.is_active if payload.is_active is not None else user.is_active
        user.role = payload.role if payload.role is not None else user.role
        await session.commit()
        await session.refresh(user)
        return public_profile(user)


@app.post("/api/admin/users/{user_id}/reset-password")
async def admin_reset_password(user_id: int, payload: AdminPasswordReset, admin: User = Depends(require_admin)):
    async with app.state.db.sessionmaker() as session:
        user = await session.get(User, user_id)
        if not user:
            raise HTTPException(status_code=404, detail="User not found")
        user.password_hash = hash_password(payload.temporary_password)
        user.reset_token = None
        user.reset_token_expires_at = None
        await session.commit()
    return {"ok": True}


@app.post("/api/admin/paper/reset")
async def admin_reset_paper(admin: User = Depends(require_admin)):
    await runtime().reset_paper_account(1000.0)
    return {"ok": True, "balance": 1000.0}


@app.get("/api/admin/events")
async def admin_events(limit: int = 100, admin: User = Depends(require_admin)):
    limit = max(1, min(limit, 500))
    return await app.state.db.recent_events(limit)


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    username = valid_session(websocket.cookies.get("dq_session"), settings.session_secret or "local-development-session-secret-change-this")
    if not username:
        await websocket.close(code=4401, reason="Authentication required")
        return
    async with app.state.db.sessionmaker() as session:
        user = await session.scalar(select(User).where(User.username == username))
    if not user or not user.is_active:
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


@app.post("/api/auth/change-password")
async def change_password(payload: ChangePasswordRequest, user: User = Depends(get_current_user)):
    if not verify_password(payload.current_password, user.password_hash):
        raise HTTPException(status_code=400, detail="Current password is incorrect")
    async with app.state.db.sessionmaker() as session:
        stored_user = await session.get(User, user.id)
        stored_user.password_hash = hash_password(payload.new_password)
        stored_user.must_change_password = False
        await session.commit()
    return {"ok": True, "message": "Password changed"}


@app.get("/api/accounts/deriv")
async def deriv_accounts(user: User = Depends(get_current_user)):
    async with app.state.db.sessionmaker() as session:
        rows = (await session.scalars(select(DerivAccount).where(DerivAccount.user_id == user.id).order_by(DerivAccount.id.desc()))).all()
        return [{"id": row.id, "login_id": row.login_id, "account_type": row.account_type, "currency": row.currency, "balance": row.balance, "country": row.country, "landing_company_name": row.landing_company_name, "status": row.status, "added_at": row.added_at.isoformat(), "updated_at": row.updated_at.isoformat()} for row in rows]


@app.post("/api/accounts/deriv/onboard")
async def onboard_deriv_account(payload: DerivAccountOnboard, user: User = Depends(get_current_user)):
    try:
        details = await deriv_handshake(payload.api_token)
    except (ValueError, OSError, TimeoutError) as exc:
        raise HTTPException(status_code=400, detail=f"Deriv account handshake failed: {exc}") from exc
    except Exception as exc:
        logger.warning("Deriv account handshake failed for user %s: %s", user.id, exc)
        raise HTTPException(status_code=502, detail="Could not complete the Deriv account handshake") from exc
    async with app.state.db.sessionmaker() as session:
        row = await session.scalar(select(DerivAccount).where(DerivAccount.user_id == user.id, DerivAccount.login_id == details["login_id"]))
        if row:
            row.account_type = details["account_type"]
            row.currency = details["currency"]
            row.balance = details["balance"]
            row.country = details["country"]
            row.landing_company_name = details["landing_company_name"]
            row.token_ciphertext = encrypt_token(payload.api_token)
            row.status = details["account_status"]
        else:
            row = DerivAccount(user_id=user.id, login_id=details["login_id"], account_type=details["account_type"], currency=details["currency"], balance=details["balance"], country=details["country"], landing_company_name=details["landing_company_name"], token_ciphertext=encrypt_token(payload.api_token), status=details["account_status"])
            session.add(row)
        await session.commit()
        await session.refresh(row)
        result = {"id": row.id, "login_id": row.login_id, "account_type": row.account_type, "currency": row.currency, "balance": row.balance, "status": row.status, "country": details["country"], "landing_company_name": details["landing_company_name"], "added_at": row.added_at.isoformat()}
    return {"ok": True, "account": result}


@app.post("/api/accounts/deriv/{account_id}/refresh")
async def refresh_deriv_account(account_id: int, user: User = Depends(get_current_user)):
    async with app.state.db.sessionmaker() as session:
        row = await session.scalar(select(DerivAccount).where(DerivAccount.id == account_id, DerivAccount.user_id == user.id))
        if not row:
            raise HTTPException(status_code=404, detail="Deriv account not found")
        token = decrypt_token(row.token_ciphertext)
    try:
        details = await deriv_handshake(token)
    except Exception as exc:
        logger.warning("Deriv account refresh failed for user %s/account %s: %s", user.id, account_id, exc)
        raise HTTPException(status_code=502, detail="Could not refresh the Deriv account handshake") from exc
    async with app.state.db.sessionmaker() as session:
        row = await session.get(DerivAccount, account_id)
        row.account_type = details["account_type"]
        row.currency = details["currency"]
        row.balance = details["balance"]
        row.country = details["country"]
        row.landing_company_name = details["landing_company_name"]
        row.status = details["account_status"]
        await session.commit()
    return {"ok": True, "account": {"id": account_id, **details}}

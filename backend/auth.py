import hashlib
import hmac
import secrets
import time
from datetime import datetime, timedelta, timezone

from fastapi import Depends, HTTPException, Request
from sqlalchemy import select, func

try:
    from argon2 import PasswordHasher
except ImportError:
    PasswordHasher = None

try:
    from passlib.hash import bcrypt
except Exception:
    bcrypt = None

_password_hasher = PasswordHasher() if PasswordHasher else None

from backend.models import User


def hash_password(password: str) -> str:
    if _password_hasher is not None:
        return _password_hasher.hash(password)
    if bcrypt is not None:
        return bcrypt.hash(password)
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 200_000).hex()
    return f"pbkdf2${salt}${digest}"


def verify_password(password: str, stored: str) -> bool:
    if stored.startswith("pbkdf2$"):
        _, salt, expected = stored.split("$", 2)
        actual = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 200_000).hex()
        return hmac.compare_digest(actual, expected)
    if _password_hasher is not None:
        try:
            return _password_hasher.verify(stored, password)
        except Exception:
            return False
    if bcrypt is not None:
        try:
            return bcrypt.verify(password, stored)
        except Exception:
            return False
    return False


def session_value(username: str, expiry: int, secret: str) -> str:
    payload = f"{username}:{expiry}"
    signature = hmac.new(secret.encode(), payload.encode(), hashlib.sha256).hexdigest()
    return f"{payload}:{signature}"


def valid_session(value: str | None, secret: str) -> str | None:
    if not value:
        return None
    try:
        username, expiry_text, signature = value.rsplit(":", 2)
        expiry = int(expiry_text)
        if expiry < int(time.time()):
            return None
        expected = session_value(username, expiry, secret).rsplit(":", 1)[1]
        return username if hmac.compare_digest(signature, expected) else None
    except (ValueError, TypeError):
        return None


async def get_current_user(request: Request):
    db = request.app.state.db
    settings = request.app.state.settings
    cookie = request.cookies.get("dq_session")
    username = valid_session(cookie, settings.session_secret)
    if not username:
        raise HTTPException(status_code=401, detail="Authentication required")
    async with db.sessionmaker() as session:
        user = await session.scalar(select(User).where(User.username == username))
        if not user or not user.is_active:
            raise HTTPException(status_code=401, detail="Authentication required")
        return user


async def require_admin(user: User = Depends(get_current_user)):
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="Admin access required")
    return user


def public_profile(user: User) -> dict:
    return {"id": user.id, "username": user.username, "email": user.email, "role": user.role, "is_active": user.is_active, "must_change_password": user.must_change_password}


def reset_token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()

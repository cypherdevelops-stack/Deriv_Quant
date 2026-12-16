import os
import secrets
from dataclasses import dataclass
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

# Load a simple .env file without requiring an additional package.
_env_file = BASE_DIR / ".env"
if _env_file.exists():
    for _line in _env_file.read_text(encoding="utf-8").splitlines():
        _line = _line.strip()
        if not _line or _line.startswith("#") or "=" not in _line:
            continue
        _key, _value = _line.split("=", 1)
        os.environ.setdefault(_key.strip(), _value.strip().strip('"').strip("'"))


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default


def _local_secret() -> str:
    secret_path = BASE_DIR / ".local_session_secret"
    try:
        secret = secret_path.read_text(encoding="ascii").strip()
        if len(secret) >= 32:
            return secret
    except OSError:
        pass
    secret = secrets.token_urlsafe(48)
    secret_path.write_text(secret, encoding="ascii")
    try:
        secret_path.chmod(0o600)
    except OSError:
        pass
    return secret


_APP_HOST = os.getenv("APP_HOST", "127.0.0.1")
_LOCAL = _APP_HOST in ("127.0.0.1", "localhost", "::1")
_CONFIGURED_SECRET = os.getenv("SESSION_SECRET", "")
if not _CONFIGURED_SECRET and _LOCAL:
    _CONFIGURED_SECRET = _local_secret()


@dataclass(frozen=True)
class Settings:
    app_host: str = _APP_HOST
    app_port: int = _env_int("PORT", _env_int("APP_PORT", 8000))
    log_level: str = os.getenv("LOG_LEVEL", "INFO")
    database_path: str = os.getenv("DATABASE_PATH", str(BASE_DIR / "data" / "deriv_quant.sqlite3"))
    database_url: str = os.getenv("DATABASE_URL", "")
    deriv_app_id: str = os.getenv("DERIV_APP_ID", "1089")
    deriv_ws_url: str = os.getenv("DERIV_WS_URL", "wss://api.derivws.com/trading/v1/options/ws/public")
    deriv_account_ws_url: str = os.getenv("DERIV_ACCOUNT_WS_URL", "wss://ws.derivws.com/websockets/v3")
    reconnect_max_seconds: int = _env_int("RECONNECT_MAX_SECONDS", 30)
    app_username: str = os.getenv("APP_USERNAME", "")
    app_password: str = os.getenv("APP_PASSWORD", "")
    admin_email: str = os.getenv("ADMIN_EMAIL", "")
    admin_username: str = os.getenv("ADMIN_USERNAME", "")
    session_secret: str = _CONFIGURED_SECRET
    cookie_secure: bool = os.getenv("COOKIE_SECURE", "false").lower() in ("1", "true", "yes")
    bootstrap_admin_username: str = os.getenv("BOOTSTRAP_ADMIN_USERNAME", os.getenv("ADMIN_USERNAME", "cypher"))
    bootstrap_admin_email: str = os.getenv("BOOTSTRAP_ADMIN_EMAIL", os.getenv("ADMIN_EMAIL", "cypherdevelops@gmail.com"))
    bootstrap_admin_password: str = os.getenv("BOOTSTRAP_ADMIN_PASSWORD", "12345")
    email_backend: str = os.getenv("EMAIL_BACKEND", "smtp")
    email_host: str = os.getenv("EMAIL_HOST", os.getenv("SMTP_HOST", ""))
    email_port: int = _env_int("EMAIL_PORT", _env_int("SMTP_PORT", 587))
    email_host_user: str = os.getenv("EMAIL_HOST_USER", os.getenv("SMTP_USER", ""))
    email_host_password: str = os.getenv("EMAIL_HOST_PASSWORD", os.getenv("SMTP_PASSWORD", ""))
    email_use_tls: bool = os.getenv("EMAIL_USE_TLS", os.getenv("SMTP_USE_TLS", "true")).lower() in ("1", "true", "yes")
    email_use_ssl: bool = os.getenv("EMAIL_USE_SSL", "false").lower() in ("1", "true", "yes")
    email_from: str = os.getenv("DEFAULT_FROM_EMAIL", os.getenv("SMTP_FROM", os.getenv("EMAIL_HOST_USER", "")))
    public_base_url: str = os.getenv("PUBLIC_BASE_URL", "").rstrip("/")


settings = Settings()

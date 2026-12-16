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


_APP_HOST = os.getenv("APP_HOST", "127.0.0.1")
_LOCAL = _APP_HOST in ("127.0.0.1", "localhost", "::1")
_CONFIGURED_SECRET = os.getenv("SESSION_SECRET", "")
if not _CONFIGURED_SECRET:
    _CONFIGURED_SECRET = secrets.token_urlsafe(48) if _LOCAL else ""


@dataclass(frozen=True)
class Settings:
    app_host: str = _APP_HOST
    app_port: int = _env_int("PORT", _env_int("APP_PORT", 8000))
    log_level: str = os.getenv("LOG_LEVEL", "INFO")
    database_path: str = os.getenv("DATABASE_PATH", str(BASE_DIR / "data" / "deriv_quant.sqlite3"))
    database_url: str = os.getenv("DATABASE_URL", "")
    deriv_app_id: str = os.getenv("DERIV_APP_ID", "1089")
    deriv_ws_url: str = os.getenv("DERIV_WS_URL", "wss://api.derivws.com/trading/v1/options/ws/public")
    reconnect_max_seconds: int = _env_int("RECONNECT_MAX_SECONDS", 30)
    app_username: str = os.getenv("APP_USERNAME", "")
    app_password: str = os.getenv("APP_PASSWORD", "")
    admin_email: str = os.getenv("ADMIN_EMAIL", "")
    admin_username: str = os.getenv("ADMIN_USERNAME", "")
    session_secret: str = _CONFIGURED_SECRET
    cookie_secure: bool = os.getenv("COOKIE_SECURE", "false").lower() in ("1", "true", "yes")


settings = Settings()

from datetime import datetime, timezone
from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Integer, String, UniqueConstraint, Index
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utcnow():
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(16), default="user")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    reset_token: Mapped[str | None] = mapped_column(String(64), nullable=True)
    reset_token_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    activation_token: Mapped[str | None] = mapped_column(String(64), nullable=True, unique=True)
    activation_token_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    must_change_password: Mapped[bool] = mapped_column(Boolean, default=False)


class AppSettings(Base):
    __tablename__ = "app_settings"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    selected_symbols: Mapped[list] = mapped_column(JSON, default=list)
    enabled_strategies: Mapped[list] = mapped_column(JSON, default=list)
    paper_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    auto_paper_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    paper_balance: Mapped[float] = mapped_column(Float, default=1000.0)
    stake: Mapped[float] = mapped_column(Float, default=1.0)
    assumed_payout: Mapped[float] = mapped_column(Float, default=0.8)
    tick_duration: Mapped[int] = mapped_column(Integer, default=20)
    max_open_positions: Mapped[int] = mapped_column(Integer, default=5)
    daily_loss_limit: Mapped[float] = mapped_column(Float, default=20.0)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class Candle1M(Base):
    __tablename__ = "candles_1m"
    __table_args__ = (UniqueConstraint("symbol", "bucket_ts", name="uq_candle_symbol_bucket"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    symbol: Mapped[str] = mapped_column(String(32), index=True)
    bucket_ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    open: Mapped[float] = mapped_column(Float)
    high: Mapped[float] = mapped_column(Float)
    low: Mapped[float] = mapped_column(Float)
    close: Mapped[float] = mapped_column(Float)
    tick_count: Mapped[int] = mapped_column(Integer, default=1)


class Signal(Base):
    __tablename__ = "signals"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    symbol: Mapped[str] = mapped_column(String(32), index=True)
    strategy: Mapped[str] = mapped_column(String(32))
    direction: Mapped[str] = mapped_column(String(8))
    confidence: Mapped[float] = mapped_column(Float)
    quote: Mapped[float] = mapped_column(Float)
    reason: Mapped[str] = mapped_column(String(500))


class PaperTrade(Base):
    __tablename__ = "paper_trades"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    signal_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("signals.id", ondelete="SET NULL"), nullable=True, index=True)
    symbol: Mapped[str] = mapped_column(String(32), index=True)
    direction: Mapped[str] = mapped_column(String(8))
    stake: Mapped[float] = mapped_column(Float)
    assumed_payout: Mapped[float] = mapped_column(Float)
    entry_quote: Mapped[float] = mapped_column(Float)
    exit_quote: Mapped[float | None] = mapped_column(Float, nullable=True)
    ticks_target: Mapped[int] = mapped_column(Integer)
    ticks_elapsed: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(8), default="OPEN", index=True)
    pnl: Mapped[float] = mapped_column(Float, default=0.0)
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class SystemEvent(Base):
    __tablename__ = "system_events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    level: Mapped[str] = mapped_column(String(16), default="INFO")
    category: Mapped[str] = mapped_column(String(32), index=True)
    message: Mapped[str] = mapped_column(String(1000))


class SettingKV(Base):
    __tablename__ = "setting_values"
    key: Mapped[str] = mapped_column(String(128), primary_key=True)
    value: Mapped[dict] = mapped_column(JSON)


class SchemaMigration(Base):
    __tablename__ = "schema_migrations"
    revision: Mapped[str] = mapped_column(String(32), primary_key=True)
    applied_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class DerivAccount(Base):
    __tablename__ = "deriv_accounts"
    __table_args__ = (UniqueConstraint("user_id", "login_id", name="uq_deriv_account_user_login"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    login_id: Mapped[str] = mapped_column(String(64), index=True)
    account_type: Mapped[str] = mapped_column(String(16))
    currency: Mapped[str] = mapped_column(String(12), default="")
    balance: Mapped[float] = mapped_column(Float, default=0.0)
    country: Mapped[str] = mapped_column(String(64), default="")
    landing_company_name: Mapped[str] = mapped_column(String(128), default="")
    token_ciphertext: Mapped[str] = mapped_column(String(2048))
    status: Mapped[str] = mapped_column(String(16), default="connected")
    added_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

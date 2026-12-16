import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import delete, event, select, update, func
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from backend.models import Base, User, AppSettings, Candle1M, Signal, PaperTrade, SystemEvent, SettingKV


class Database:
    def __init__(self, path: str, database_url: str | None = None):
        self.path = Path(path)
        self.database_url = database_url or f"sqlite+aiosqlite:///{path}"
        if self.database_url.startswith("sqlite"):
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self.engine = create_async_engine(self.database_url, echo=False, pool_pre_ping=True)
        if self.database_url.startswith("sqlite"):
            @event.listens_for(self.engine.sync_engine, "connect")
            def set_sqlite_pragma(dbapi_connection, _):
                cursor = dbapi_connection.cursor()
                cursor.execute("PRAGMA journal_mode=WAL")
                cursor.execute("PRAGMA foreign_keys=ON")
                cursor.close()
        self.sessionmaker = async_sessionmaker(self.engine, expire_on_commit=False, class_=AsyncSession)

    async def initialize(self) -> None:
        legacy_tables = {}
        if self.database_url.startswith("sqlite"):
            async with self.engine.begin() as conn:
                for name, required in (("app_settings", {"id", "selected_symbols"}), ("signals", {"timestamp", "quote"}), ("paper_trades", {"assumed_payout", "entry_quote"})):
                    exists = await conn.exec_driver_sql("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,))
                    if exists.first():
                        columns = {row[1] for row in (await conn.exec_driver_sql(f"PRAGMA table_info({name})")).all()}
                        if not required.issubset(columns):
                            legacy = f"{name}_legacy"
                            await conn.exec_driver_sql(f"ALTER TABLE {name} RENAME TO {legacy}")
                            legacy_tables[name] = legacy
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with self.sessionmaker() as session:
            row = await session.scalar(select(AppSettings).limit(1))
            if not row:
                legacy_config = {}
                legacy_name = legacy_tables.get("app_settings")
                if legacy_name:
                    async with self.engine.connect() as conn:
                        result = await conn.exec_driver_sql(f"SELECT value FROM {legacy_name} WHERE key='runtime_config' LIMIT 1")
                        record = result.first()
                        if record:
                            try:
                                legacy_config = json.loads(record[0])
                            except (TypeError, json.JSONDecodeError):
                                legacy_config = {}
                session.add(AppSettings(
                    selected_symbols=legacy_config.get("selected_symbols", ["R_10", "R_25", "R_50", "R_75", "R_100"]),
                    enabled_strategies=legacy_config.get("enabled_strategies", ["trend", "mean_reversion", "breakout"]),
                    paper_enabled=legacy_config.get("paper_enabled", False), auto_paper_enabled=legacy_config.get("auto_paper", False),
                    paper_balance=legacy_config.get("paper_balance", 1000.0), stake=legacy_config.get("stake", 1.0),
                    assumed_payout=legacy_config.get("payout_rate", 0.8), tick_duration=legacy_config.get("duration_ticks", 20),
                    max_open_positions=legacy_config.get("max_open_positions", 5), daily_loss_limit=legacy_config.get("daily_loss_limit", 20.0),
                ))
                await session.commit()
            await self._migrate_legacy_rows(legacy_tables)

    async def _migrate_legacy_rows(self, legacy_tables: dict[str, str]) -> None:
        async with self.sessionmaker() as session:
            if "signals" in legacy_tables and not await session.scalar(select(func.count()).select_from(Signal)):
                async with self.engine.connect() as conn:
                    rows = (await conn.exec_driver_sql(f"SELECT id, created_at, symbol, strategy, direction, confidence, price, reason FROM {legacy_tables['signals']} ORDER BY id")).mappings().all()
                for r in rows:
                    session.add(Signal(id=r["id"], timestamp=self._parse_dt(r["created_at"]), symbol=r["symbol"], strategy=r["strategy"], direction=r["direction"], confidence=r["confidence"], quote=r["price"], reason=r["reason"]))
                await session.commit()
            if "paper_trades" in legacy_tables and not await session.scalar(select(func.count()).select_from(PaperTrade)):
                async with self.engine.connect() as conn:
                    rows = (await conn.exec_driver_sql(f"SELECT id, signal_id, opened_at, closed_at, symbol, direction, entry_price, exit_price, stake, payout_rate, duration_ticks, ticks_elapsed, status, outcome, pnl FROM {legacy_tables['paper_trades']} ORDER BY id")).mappings().all()
                for r in rows:
                    outcome = r["outcome"] or ""
                    status = "OPEN" if r["status"] == "OPEN" else "WON" if outcome == "WIN" else "LOST" if outcome == "LOSS" else "DRAW"
                    session.add(PaperTrade(id=r["id"], signal_id=r["signal_id"], symbol=r["symbol"], direction=r["direction"], stake=r["stake"], assumed_payout=r["payout_rate"], entry_quote=r["entry_price"], exit_quote=r["exit_price"], ticks_target=r["duration_ticks"], ticks_elapsed=r["ticks_elapsed"], status=status, pnl=r["pnl"] or 0.0, opened_at=self._parse_dt(r["opened_at"]), closed_at=self._parse_dt(r["closed_at"]) if r["closed_at"] else None))
                await session.commit()
            if "app_settings" in legacy_tables and not await session.scalar(select(AppSettings).limit(1)):
                async with self.engine.connect() as conn:
                    result = await conn.exec_driver_sql(f"SELECT value FROM {legacy_tables['app_settings']} WHERE key='runtime_config' LIMIT 1")
                    record = result.first()
                    if record:
                        try:
                            legacy_config = json.loads(record[0])
                            async with self.sessionmaker() as session:
                                session.add(AppSettings(
                                    selected_symbols=legacy_config.get("selected_symbols", ["R_10", "R_25", "R_50", "R_75", "R_100"]),
                                    enabled_strategies=legacy_config.get("enabled_strategies", ["trend", "mean_reversion", "breakout"]),
                                    paper_enabled=legacy_config.get("paper_enabled", False), auto_paper_enabled=legacy_config.get("auto_paper", False),
                                    paper_balance=legacy_config.get("paper_balance", 1000.0), stake=legacy_config.get("stake", 1.0),
                                    assumed_payout=legacy_config.get("payout_rate", 0.8), tick_duration=legacy_config.get("duration_ticks", 20),
                                    max_open_positions=legacy_config.get("max_open_positions", 5), daily_loss_limit=legacy_config.get("daily_loss_limit", 20.0),
                                ))
                                await session.commit()
                        except (TypeError, json.JSONDecodeError):
                            pass
            if "signals" in legacy_tables or "paper_trades" in legacy_tables:
                async with self.engine.connect() as conn:
                    await conn.exec_driver_sql("DROP TABLE IF EXISTS signals_legacy")
                    await conn.exec_driver_sql("DROP TABLE IF EXISTS paper_trades_legacy")
                    await conn.exec_driver_sql("DROP TABLE IF EXISTS app_settings_legacy")

    async def close(self) -> None:
        await self.engine.dispose()

    async def get_setting(self, key: str, default: Any = None) -> Any:
        if key == "runtime_config":
            async with self.sessionmaker() as session:
                row = await session.scalar(select(AppSettings).limit(1))
                if not row:
                    return default
                return {
                    "selected_symbols": row.selected_symbols or [],
                    "enabled_strategies": row.enabled_strategies or [],
                    "paper_enabled": row.paper_enabled,
                    "auto_paper": row.auto_paper_enabled,
                    "paper_balance": row.paper_balance,
                    "stake": row.stake,
                    "payout_rate": row.assumed_payout,
                    "duration_ticks": row.tick_duration,
                    "max_open_positions": row.max_open_positions,
                    "daily_loss_limit": row.daily_loss_limit,
                }
        async with self.sessionmaker() as session:
            row = await session.get(SettingKV, key)
            return row.value if row else default

    async def set_setting(self, key: str, value: Any) -> None:
        if key != "runtime_config":
            async with self.sessionmaker() as session:
                row = await session.get(SettingKV, key)
                if row:
                    row.value = value
                else:
                    session.add(SettingKV(key=key, value=value))
                await session.commit()
            return
        async with self.sessionmaker() as session:
            row = await session.scalar(select(AppSettings).limit(1))
            if not row:
                row = AppSettings(); session.add(row)
            row.selected_symbols = value.get("selected_symbols", row.selected_symbols or [])
            row.enabled_strategies = value.get("enabled_strategies", row.enabled_strategies or [])
            row.paper_enabled = bool(value.get("paper_enabled", row.paper_enabled))
            row.auto_paper_enabled = bool(value.get("auto_paper", value.get("auto_paper_enabled", row.auto_paper_enabled)))
            row.paper_balance = float(value.get("paper_balance", row.paper_balance))
            row.stake = float(value.get("stake", row.stake))
            row.assumed_payout = float(value.get("payout_rate", value.get("assumed_payout", row.assumed_payout)))
            row.tick_duration = int(value.get("duration_ticks", value.get("tick_duration", row.tick_duration)))
            row.max_open_positions = int(value.get("max_open_positions", row.max_open_positions))
            row.daily_loss_limit = float(value.get("daily_loss_limit", row.daily_loss_limit))
            await session.commit()

    async def add_event(self, event_type: str, payload: dict, created_at: str) -> int:
        level = payload.pop("level", "INFO") if isinstance(payload, dict) else "INFO"
        category = str(event_type)
        message = str(payload.get("message", json.dumps(payload, default=str)))
        async with self.sessionmaker() as session:
            item = SystemEvent(timestamp=self._parse_dt(created_at), level=level, category=category, message=message)
            session.add(item); await session.commit(); await session.refresh(item)
            return item.id

    async def log_event(self, level: str, category: str, message: str) -> int:
        return await self.add_event(category, {"level": level, "message": message}, datetime.now(timezone.utc).isoformat())

    async def recent_events(self, limit: int = 100) -> list[dict]:
        async with self.sessionmaker() as session:
            rows = (await session.scalars(select(SystemEvent).order_by(SystemEvent.id.desc()).limit(limit))).all()
            return [{"id": r.id, "created_at": r.timestamp.isoformat(), "timestamp": r.timestamp.isoformat(), "level": r.level, "type": r.category, "category": r.category, "message": r.message} for r in rows]

    async def add_signal(self, signal: dict) -> int:
        async with self.sessionmaker() as session:
            item = Signal(timestamp=self._parse_dt(signal.get("created_at", signal.get("timestamp"))), symbol=signal["symbol"], strategy=signal["strategy"], direction=signal["direction"], confidence=float(signal["confidence"]), quote=float(signal.get("price", signal.get("quote", 0))), reason=signal["reason"])
            session.add(item); await session.commit(); await session.refresh(item)
            return item.id

    async def recent_signals(self, limit: int = 100) -> list[dict]:
        async with self.sessionmaker() as session:
            rows = (await session.scalars(select(Signal).order_by(Signal.id.desc()).limit(limit))).all()
            return [{"id": r.id, "created_at": r.timestamp.isoformat(), "timestamp": r.timestamp.isoformat(), "symbol": r.symbol, "strategy": r.strategy, "direction": r.direction, "confidence": r.confidence, "price": r.quote, "quote": r.quote, "reason": r.reason} for r in rows]

    async def get_signal(self, signal_id: int) -> dict | None:
        async with self.sessionmaker() as session:
            r = await session.get(Signal, signal_id)
            return None if not r else {"id": r.id, "created_at": r.timestamp.isoformat(), "symbol": r.symbol, "strategy": r.strategy, "direction": r.direction, "confidence": r.confidence, "price": r.quote, "reason": r.reason}

    async def create_paper_trade(self, trade: dict) -> int:
        async with self.sessionmaker() as session:
            item = PaperTrade(signal_id=trade.get("signal_id"), symbol=trade["symbol"], direction=trade["direction"], stake=float(trade["stake"]), assumed_payout=float(trade.get("payout_rate", trade.get("assumed_payout", 0.8))), entry_quote=float(trade["entry_price"]), ticks_target=int(trade["duration_ticks"]), ticks_elapsed=int(trade.get("ticks_elapsed", 0)), status="OPEN", pnl=0.0, opened_at=self._parse_dt(trade["opened_at"]))
            session.add(item)
            try:
                await session.commit()
            except Exception:
                await session.rollback(); raise
            await session.refresh(item); return item.id

    async def update_trade_progress(self, trade_id: int, ticks_elapsed: int) -> None:
        async with self.sessionmaker() as session:
            await session.execute(update(PaperTrade).where(PaperTrade.id == trade_id, PaperTrade.status == "OPEN").values(ticks_elapsed=ticks_elapsed)); await session.commit()

    async def settle_trade(self, trade_id: int, closed_at: str, exit_price: float, outcome: str, pnl: float) -> None:
        status = "WON" if outcome == "WIN" else "LOST" if outcome == "LOSS" else "DRAW"
        async with self.sessionmaker() as session:
            await session.execute(update(PaperTrade).where(PaperTrade.id == trade_id, PaperTrade.status == "OPEN").values(exit_quote=float(exit_price), pnl=float(pnl), status=status, closed_at=self._parse_dt(closed_at)))
            await session.commit()

    async def paper_pnl_since(self, start_iso: str) -> float:
        async with self.sessionmaker() as session:
            row = await session.scalar(select(func.coalesce(func.sum(PaperTrade.pnl), 0)).where(PaperTrade.closed_at.is_not(None), PaperTrade.closed_at >= self._parse_dt(start_iso)))
            return float(row or 0)

    async def has_paper_trade(self, signal_id: int) -> bool:
        async with self.sessionmaker() as session:
            row = await session.scalar(select(PaperTrade.id).where(PaperTrade.signal_id == signal_id).limit(1)); return row is not None

    async def open_paper_trades(self) -> list[dict]:
        async with self.sessionmaker() as session:
            rows = (await session.scalars(select(PaperTrade).where(PaperTrade.status == "OPEN").order_by(PaperTrade.id))).all(); return [self._trade_dict(r) for r in rows]

    async def recent_paper_trades(self, limit: int = 100) -> list[dict]:
        async with self.sessionmaker() as session:
            rows = (await session.scalars(select(PaperTrade).order_by(PaperTrade.id.desc()).limit(limit))).all(); return [self._trade_dict(r) for r in rows]

    async def paper_stats(self) -> dict:
        async with self.sessionmaker() as session:
            rows = (await session.scalars(select(PaperTrade))).all()
            total = len(rows); open_count = sum(r.status == "OPEN" for r in rows)
            closed = [r for r in rows if r.status != "OPEN"]
            wins = sum(r.status in ("WON", "WIN") for r in closed); losses = sum(r.status in ("LOST", "LOSS") for r in closed); draws = sum(r.status in ("DRAW",) for r in closed)
            pnl = sum(r.pnl or 0 for r in closed)
            return {"total": total, "open_count": open_count, "closed_count": len(closed), "wins": wins, "losses": losses, "draws": draws, "pnl": round(pnl, 2), "win_rate": round(wins / max(wins + losses, 1) * 100, 2)}

    async def upsert_candle(self, symbol: str, bucket_ts: datetime, values: dict) -> None:
        async with self.sessionmaker() as session:
            row = await session.scalar(select(Candle1M).where(Candle1M.symbol == symbol, Candle1M.bucket_ts == bucket_ts))
            if row:
                row.high = max(row.high, values["high"]); row.low = min(row.low, values["low"]); row.close = values["close"]; row.tick_count = values["tick_count"]
            else:
                session.add(Candle1M(symbol=symbol, bucket_ts=bucket_ts, open=values["open"], high=values["high"], low=values["low"], close=values["close"], tick_count=values["tick_count"]))
            await session.commit()

    async def recent_candles(self, symbol: str, limit: int = 500) -> list[dict]:
        async with self.sessionmaker() as session:
            rows = (await session.scalars(select(Candle1M).where(Candle1M.symbol == symbol).order_by(Candle1M.bucket_ts.desc()).limit(limit))).all()
            return [{"symbol": r.symbol, "bucket_ts": r.bucket_ts.isoformat(), "open": r.open, "high": r.high, "low": r.low, "close": r.close, "tick_count": r.tick_count} for r in reversed(rows)]

    @staticmethod
    def _parse_dt(value: str | datetime | None) -> datetime:
        if isinstance(value, datetime): return value
        if not value: return datetime.now(timezone.utc)
        return datetime.fromisoformat(value.replace("Z", "+00:00"))

    @staticmethod
    def _trade_dict(r: PaperTrade) -> dict:
        outcome = "WIN" if r.status in ("WON", "WIN") else "LOSS" if r.status in ("LOST", "LOSS") else "DRAW" if r.status == "DRAW" else None
        return {"id": r.id, "signal_id": r.signal_id, "symbol": r.symbol, "strategy": "", "direction": r.direction, "entry_price": r.entry_quote, "exit_price": r.exit_quote, "entry_quote": r.entry_quote, "exit_quote": r.exit_quote, "stake": r.stake, "payout_rate": r.assumed_payout, "assumed_payout": r.assumed_payout, "duration_ticks": r.ticks_target, "ticks_target": r.ticks_target, "ticks_elapsed": r.ticks_elapsed, "status": "CLOSED" if outcome else r.status, "outcome": outcome, "pnl": r.pnl or 0.0, "opened_at": r.opened_at.isoformat(), "closed_at": r.closed_at.isoformat() if r.closed_at else None}

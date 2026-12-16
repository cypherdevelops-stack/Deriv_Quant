import asyncio
import json
import sqlite3
from pathlib import Path
from typing import Any


class Database:
    """Small SQLite persistence layer using the Python standard library only.

    All methods are async and serialized to prevent overlapping operations on the
    shared connection. Database statements are intentionally short and local.
    """
    def __init__(self, path: str):
        self.path = Path(path)
        self.connection: sqlite3.Connection | None = None
        self._lock = asyncio.Lock()

    async def initialize(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(self.path, check_same_thread=False)
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA journal_mode=WAL")
        self.connection.execute("PRAGMA foreign_keys=ON")
        self.connection.executescript("""
        CREATE TABLE IF NOT EXISTS app_settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at TEXT NOT NULL,
            event_type TEXT NOT NULL,
            payload TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS signals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at TEXT NOT NULL,
            symbol TEXT NOT NULL,
            strategy TEXT NOT NULL,
            direction TEXT NOT NULL,
            confidence REAL NOT NULL,
            price REAL NOT NULL,
            reason TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_signals_created ON signals(created_at DESC);
        CREATE TABLE IF NOT EXISTS paper_trades (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            signal_id INTEGER,
            opened_at TEXT NOT NULL,
            closed_at TEXT,
            symbol TEXT NOT NULL,
            strategy TEXT NOT NULL,
            direction TEXT NOT NULL,
            entry_price REAL NOT NULL,
            exit_price REAL,
            stake REAL NOT NULL,
            payout_rate REAL NOT NULL,
            duration_ticks INTEGER NOT NULL,
            ticks_elapsed INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL,
            outcome TEXT,
            pnl REAL,
            FOREIGN KEY(signal_id) REFERENCES signals(id)
        );
        CREATE INDEX IF NOT EXISTS idx_paper_status ON paper_trades(status);
        CREATE INDEX IF NOT EXISTS idx_paper_opened ON paper_trades(opened_at DESC);
        CREATE INDEX IF NOT EXISTS idx_paper_closed ON paper_trades(closed_at DESC);
        CREATE UNIQUE INDEX IF NOT EXISTS idx_paper_signal_unique ON paper_trades(signal_id) WHERE signal_id IS NOT NULL;
        """)
        self.connection.commit()

    def _db(self) -> sqlite3.Connection:
        if self.connection is None:
            raise RuntimeError("Database has not been initialized")
        return self.connection

    async def close(self) -> None:
        async with self._lock:
            if self.connection is not None:
                self.connection.close()
                self.connection = None

    async def get_setting(self, key: str, default: Any = None) -> Any:
        async with self._lock:
            row = self._db().execute("SELECT value FROM app_settings WHERE key=?", (key,)).fetchone()
            return json.loads(row["value"]) if row else default

    async def set_setting(self, key: str, value: Any) -> None:
        async with self._lock:
            db = self._db()
            db.execute("INSERT INTO app_settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, json.dumps(value)))
            db.commit()

    async def add_event(self, event_type: str, payload: dict, created_at: str) -> int:
        async with self._lock:
            db = self._db()
            cur = db.execute("INSERT INTO events(created_at,event_type,payload) VALUES(?,?,?)", (created_at, event_type, json.dumps(payload)))
            db.commit()
            return int(cur.lastrowid)

    async def recent_events(self, limit: int = 50) -> list[dict]:
        async with self._lock:
            rows = self._db().execute("SELECT * FROM events ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
            return [{"id": r["id"], "created_at": r["created_at"], "type": r["event_type"], **json.loads(r["payload"])} for r in rows]

    async def add_signal(self, signal: dict) -> int:
        async with self._lock:
            db = self._db()
            cur = db.execute("INSERT INTO signals(created_at,symbol,strategy,direction,confidence,price,reason) VALUES(?,?,?,?,?,?,?)", (signal["created_at"], signal["symbol"], signal["strategy"], signal["direction"], signal["confidence"], signal["price"], signal["reason"]))
            db.commit()
            return int(cur.lastrowid)

    async def recent_signals(self, limit: int = 100) -> list[dict]:
        async with self._lock:
            rows = self._db().execute("SELECT * FROM signals ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
            return [dict(r) for r in rows]

    async def get_signal(self, signal_id: int) -> dict | None:
        async with self._lock:
            row = self._db().execute("SELECT * FROM signals WHERE id=?", (signal_id,)).fetchone()
            return dict(row) if row else None

    async def create_paper_trade(self, trade: dict) -> int:
        async with self._lock:
            db = self._db()
            cur = db.execute("""INSERT INTO paper_trades(signal_id,opened_at,symbol,strategy,direction,entry_price,stake,payout_rate,duration_ticks,ticks_elapsed,status) VALUES(?,?,?,?,?,?,?,?,?,?,?)""", (trade.get("signal_id"), trade["opened_at"], trade["symbol"], trade["strategy"], trade["direction"], trade["entry_price"], trade["stake"], trade["payout_rate"], trade["duration_ticks"], trade.get("ticks_elapsed", 0), "OPEN"))
            db.commit()
            return int(cur.lastrowid)

    async def update_trade_progress(self, trade_id: int, ticks_elapsed: int) -> None:
        async with self._lock:
            db = self._db()
            db.execute("UPDATE paper_trades SET ticks_elapsed=? WHERE id=? AND status='OPEN'", (ticks_elapsed, trade_id))
            db.commit()

    async def settle_trade(self, trade_id: int, closed_at: str, exit_price: float, outcome: str, pnl: float) -> None:
        async with self._lock:
            db = self._db()
            db.execute("UPDATE paper_trades SET closed_at=?,exit_price=?,outcome=?,pnl=?,status='CLOSED' WHERE id=? AND status='OPEN'", (closed_at, exit_price, outcome, pnl, trade_id))
            db.commit()

    async def paper_pnl_since(self, start_iso: str) -> float:
        """Return all settled paper P/L at or after an ISO-8601 UTC boundary."""
        async with self._lock:
            row = self._db().execute(
                "SELECT COALESCE(SUM(COALESCE(pnl,0)),0) AS pnl FROM paper_trades WHERE status='CLOSED' AND closed_at >= ?",
                (start_iso,),
            ).fetchone()
            return float(row["pnl"] or 0.0)

    async def has_paper_trade(self, signal_id: int) -> bool:
        async with self._lock:
            row = self._db().execute("SELECT 1 FROM paper_trades WHERE signal_id=? LIMIT 1", (signal_id,)).fetchone()
            return row is not None

    async def open_paper_trades(self) -> list[dict]:
        async with self._lock:
            rows = self._db().execute("SELECT * FROM paper_trades WHERE status='OPEN' ORDER BY id").fetchall()
            return [dict(r) for r in rows]

    async def recent_paper_trades(self, limit: int = 100) -> list[dict]:
        async with self._lock:
            rows = self._db().execute("SELECT * FROM paper_trades ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
            return [dict(r) for r in rows]

    async def paper_stats(self) -> dict:
        async with self._lock:
            row = self._db().execute("""SELECT COUNT(*) AS total, SUM(CASE WHEN status='OPEN' THEN 1 ELSE 0 END) AS open_count, SUM(CASE WHEN status='CLOSED' THEN 1 ELSE 0 END) AS closed_count, SUM(CASE WHEN outcome='WIN' THEN 1 ELSE 0 END) AS wins, SUM(CASE WHEN outcome='LOSS' THEN 1 ELSE 0 END) AS losses, SUM(CASE WHEN outcome='DRAW' THEN 1 ELSE 0 END) AS draws, SUM(CASE WHEN status='CLOSED' THEN COALESCE(pnl,0) ELSE 0 END) AS pnl FROM paper_trades""").fetchone()
            data = {k: (v or 0) for k, v in dict(row).items()}
            closed = data["wins"] + data["losses"]
            data["win_rate"] = round((data["wins"] / closed) * 100, 2) if closed else 0.0
            return data

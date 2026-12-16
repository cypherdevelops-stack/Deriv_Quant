"""Idempotent local schema migration entry point used by the Windows launcher."""

import argparse
import asyncio

from sqlalchemy import select

from backend.config import settings
from backend.database import Database
from backend.models import SchemaMigration

CURRENT_REVISION = "20261216_03"


async def _ensure_columns(db: Database) -> None:
    columns = {
        "users": {
            "must_change_password": "BOOLEAN NOT NULL DEFAULT FALSE",
            "activation_token": "VARCHAR(64)",
            "activation_token_expires_at": "TIMESTAMP WITH TIME ZONE",
        },
        "deriv_accounts": {
            "country": "VARCHAR(64) NOT NULL DEFAULT ''",
            "landing_company_name": "VARCHAR(128) NOT NULL DEFAULT ''",
        },
    }
    async with db.engine.begin() as conn:
        if db.engine.dialect.name == "sqlite":
            for table, additions in columns.items():
                exists = await conn.exec_driver_sql("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,))
                if not exists.first():
                    continue
                existing = {row[1] for row in (await conn.exec_driver_sql(f"PRAGMA table_info({table})")).all()}
                for column, definition in additions.items():
                    if column not in existing:
                        await conn.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {column} {definition.replace('FALSE', '0')}")
        else:
            for table, additions in columns.items():
                for column, definition in additions.items():
                    await conn.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {column} {definition}")
        await conn.exec_driver_sql(
            "CREATE UNIQUE INDEX IF NOT EXISTS ux_users_activation_token ON users (activation_token)"
        )


async def upgrade() -> bool:
    database_url = settings.database_url or f"sqlite+aiosqlite:///{settings.database_path}"
    db = Database(settings.database_path, database_url)
    try:
        await db.initialize()
        await _ensure_columns(db)
        async with db.sessionmaker() as session:
            revision = await session.get(SchemaMigration, CURRENT_REVISION)
            if revision:
                return False
            session.add(SchemaMigration(revision=CURRENT_REVISION))
            await session.commit()
            return True
    finally:
        await db.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Check and apply Deriv Quant database migrations")
    parser.add_argument("command", choices=("upgrade",), nargs="?", default="upgrade")
    parser.parse_args()
    applied = asyncio.run(upgrade())
    print("Applied database migration revision " + CURRENT_REVISION if applied else "Database schema is up to date (" + CURRENT_REVISION + ")")


if __name__ == "__main__":
    main()

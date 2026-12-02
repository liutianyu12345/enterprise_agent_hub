"""Apply versioned workbench migrations without altering existing application tables."""

import asyncio
import os
from pathlib import Path

import psycopg

MIGRATIONS = Path(__file__).with_name("migrations")


async def migrate(connection) -> None:
    async with connection.transaction():
        await connection.execute("SELECT pg_advisory_xact_lock(665310810001)")
        await connection.execute("""
            CREATE TABLE IF NOT EXISTS workbench_schema_migrations (
                version text PRIMARY KEY,
                applied_at timestamptz NOT NULL DEFAULT clock_timestamp()
            )
        """)
        for path in sorted(MIGRATIONS.glob("*.sql")):
            cursor = await connection.execute(
                "SELECT version FROM workbench_schema_migrations WHERE version = %s", (path.stem,)
            )
            if await cursor.fetchone() is None:
                await connection.execute(path.read_text(encoding="utf-8"))
                await connection.execute(
                    "INSERT INTO workbench_schema_migrations (version) VALUES (%s)", (path.stem,)
                )


async def main() -> None:
    async with await psycopg.AsyncConnection.connect(os.environ["WORKBENCH_DATABASE_URL"]) as connection:
        await migrate(connection)
    print("Workbench schema is up to date.")


if __name__ == "__main__":
    asyncio.run(main())

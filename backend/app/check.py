"""Tests both connections and checks the tables: `python -m app.check`.

It changes nothing. It lists every table in the database and reports any
table or column the API needs that is missing; `python -m app.migrate`
adds them.
"""
from __future__ import annotations

import asyncio
import sys

from .cache import create_redis
from .config import ConfigError, Settings, load_settings
from .db import REQUIRED_COLUMNS, connect


async def _check_postgres(settings: Settings) -> bool:
    where = f"{settings.db_host}:{settings.db_port}/{settings.db_name} as {settings.db_user}"
    if settings.supabase:
        where = f"Supabase ({where})"
    try:
        con = await connect(settings)
    except Exception as error:  # noqa: BLE001 - reported, with what to check
        print(f"PostgreSQL: could NOT connect to {where}")
        print(f"  {error}")
        if settings.supabase:
            print("  Check the SUPABASE_* settings in .env; python -m app.supabase --check says more.")
        else:
            print("  Check DB_HOST, DB_PORT, DB_NAME, DB_USER and DB_PASSWORD in .env, and that the database exists.")
        return False
    try:
        version = await con.fetchval("SHOW server_version")
        print(f"PostgreSQL: connected to {where} (version {version})")
        rows = await con.fetch(
            """SELECT c.table_name, c.column_name
               FROM information_schema.columns c
               JOIN information_schema.tables t
                 ON t.table_schema = c.table_schema AND t.table_name = c.table_name
               WHERE t.table_type = 'BASE TABLE' AND c.table_schema = 'public'
               ORDER BY c.table_name, c.ordinal_position"""
        )
        tables: dict[str, set[str]] = {}
        for row in rows:
            tables.setdefault(row["table_name"], set()).add(row["column_name"])
        print(f"\nTables in public ({len(tables)}):")
        for name, columns in tables.items():
            print(f"  {name} ({len(columns)} columns)")

        problems = []
        for table, needed in REQUIRED_COLUMNS.items():
            columns = tables.get(table)
            if columns is None:
                problems.append(f"missing table {table}")
                continue
            missing = [c for c in needed if c not in columns]
            if missing:
                problems.append(f"{table} is missing: {', '.join(missing)}")
        if problems:
            print(f"\nMissing for the API ({len(problems)}):")
            for problem in problems:
                print(f"  - {problem}")
            print("Add them with: python -m app.migrate   (add --seed for demo data)")
        else:
            print(f"\nEverything the API needs is there ({len(REQUIRED_COLUMNS)} tables).")
        return True
    finally:
        await con.close()


async def _check_redis(settings: Settings) -> bool:
    redis = create_redis(settings.redis_url)
    try:
        pong = await redis.ping()
        info = await redis.info("server")
        print(f"Redis: connected to {settings.redis_where} "
              f"(version {info.get('redis_version', 'unknown')}, PING -> {'PONG' if pong else pong})")
        return True
    except Exception as error:  # noqa: BLE001
        print(f"Redis: could NOT connect to {settings.redis_where}")
        print(f"  {type(error).__name__}: {error}")
        print("  Check REDIS_URL in .env (the redis://... URL from the Redis Cloud console). If the")
        print("  database has TLS turned on, the URL must start with rediss:// (two s's).")
        return False
    finally:
        await redis.aclose()


async def _main() -> int:
    try:
        settings = load_settings()
    except ConfigError as error:
        print(error, file=sys.stderr)
        return 64
    postgres_ok = await _check_postgres(settings)
    print()
    redis_ok = await _check_redis(settings)
    return 0 if postgres_ok and redis_ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(_main()))

"""Gives the server its own limited PostgreSQL account: `python -m app.make_app_role`.

Until now the server signed in to PostgreSQL as `postgres`, a superuser: if
a query were ever abused, nothing in the database would limit it (audit
finding F18). After this, the server, the AI agent and the command-line
tools sign in as `parco_app`, which can read and write rows and nothing
else: it can't change or drop tables, switch off checks, read files on
this PC or reach other databases. Migrations and backups keep using the
administrator account, which is saved as DB_ADMIN_USER / DB_ADMIN_PASSWORD.

Run it once, while DB_USER is still the administrator. Running it again
re-applies the rights and gives parco_app a new password. The password is
random, goes only into .env, and is never printed. The new account is
tested before .env changes, so a failure changes nothing.
"""
from __future__ import annotations

import asyncio
import secrets
import sys
from dataclasses import replace

import asyncpg

from .config import ConfigError, admin_settings, load_settings
from .db import connect
from .ensure_keys import set_env_value

ROLE = "parco_app"


async def _main() -> int:
    try:
        settings = load_settings()
    except ConfigError as error:
        print(error, file=sys.stderr)
        return 64
    if settings.supabase:
        print("The server uses Supabase (USE_SUPABASE=true): its account there is made by "
              "python -m app.supabase --fix (add --new-password for a new password).", file=sys.stderr)
        return 1
    admin = admin_settings(settings)
    password = secrets.token_hex(24)
    con = await connect(admin)
    try:
        if not await con.fetchval("SELECT rolsuper OR rolcreaterole FROM pg_roles WHERE rolname = current_user"):
            print(f"{admin.db_user} can't create accounts. Run this with DB_USER set to the administrator "
                  "(postgres).", file=sys.stderr)
            return 1
        literal = await con.fetchval("SELECT quote_literal($1)", password)
        database = await con.fetchval("SELECT quote_ident(current_database())")
        exists = await con.fetchval("SELECT 1 FROM pg_roles WHERE rolname = $1", ROLE)
        async with con.transaction():
            await con.execute(
                f"{'ALTER' if exists else 'CREATE'} ROLE {ROLE} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE "
                f"NOREPLICATION NOBYPASSRLS PASSWORD {literal}")
            for grant in (
                f"GRANT CONNECT ON DATABASE {database} TO {ROLE}",
                f"GRANT USAGE ON SCHEMA public TO {ROLE}",
                f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {ROLE}",
                f"GRANT USAGE, SELECT, UPDATE ON ALL SEQUENCES IN SCHEMA public TO {ROLE}",
                # Only migrations record migrations.
                f"REVOKE INSERT, UPDATE, DELETE ON public.schema_migrations FROM {ROLE}",
                # Tables and sequences that later migrations make get the same rights.
                f"ALTER DEFAULT PRIVILEGES FOR ROLE {admin.db_user} IN SCHEMA public "
                f"GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {ROLE}",
                f"ALTER DEFAULT PRIVILEGES FOR ROLE {admin.db_user} IN SCHEMA public "
                f"GRANT USAGE, SELECT, UPDATE ON SEQUENCES TO {ROLE}",
            ):
                await con.execute(grant)
    finally:
        await con.close()

    # Test the new account before switching to it.
    app = replace(admin, db_user=ROLE, db_password=password)
    test = await connect(app)
    try:
        await test.fetchval("SELECT count(*) FROM users")
        try:
            await test.execute("CREATE TABLE parco_app_must_not_create (x int)")
            await test.execute("DROP TABLE parco_app_must_not_create")
            print(f"{ROLE} could create a table, so it isn't limited. Nothing in .env changed.", file=sys.stderr)
            return 1
        except asyncpg.InsufficientPrivilegeError:
            pass
    finally:
        await test.close()

    if not settings.db_admin_user:
        set_env_value("DB_ADMIN_USER", settings.db_user, "The administrator account, for migrations and backups "
                                                         "(app/make_app_role.py).")
        set_env_value("DB_ADMIN_PASSWORD", settings.db_password, "Its password.")
    set_env_value("DB_USER", ROLE, "The server's own limited account.")
    set_env_value("DB_PASSWORD", password, "Its password (random, made by app/make_app_role.py).")
    print(f"Done. The server now signs in to PostgreSQL as {ROLE}, which can read and write rows but can't "
          f"change tables; migrations and backups use {admin.db_user}. Restart the server to use it.")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(_main()))

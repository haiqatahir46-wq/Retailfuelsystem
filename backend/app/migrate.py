"""Brings the database's tables up to date: `python -m app.migrate`.

Each file in migrations/ runs once, in name order, inside a transaction
(all of it applies or none of it does), and is recorded in the
schema_migrations table, so running this again only applies new files.
It shares that table with the Dart backend's migrate tool, so a migration
either one applied counts as applied for both.

  --seed         also load the demo data (seed/demo.sql); does nothing if
                 it's already loaded
  --remove-demo  delete the demo owner and everything that belongs to them
                 (seed/remove_demo.sql); nothing else is touched. With
                 --seed, the demo data is removed first and loaded fresh, so
                 its year of sales ends today.

The seed/ folder, with the demo data and its login, is kept on the owner's
PC only (it is in .gitignore), so a copy of the repository has none.
"""
from __future__ import annotations

import asyncio
import re
import sys

from .config import PROJECT_DIR, ConfigError, admin_settings, load_settings
from .db import connect

MIGRATIONS_DIR = PROJECT_DIR / "migrations"
SEED_DIR = PROJECT_DIR / "seed"


def demo_login() -> tuple[str, str] | None:
    """The demo owner's email and password, from the "Sign in as:" line at
    the top of seed/demo.sql; None when that file isn't on this PC."""
    try:
        text = (SEED_DIR / "demo.sql").read_text(encoding="utf-8")
    except OSError:
        return None
    found = re.search(r"Sign in as:\s*(\S+)\s*/\s*(\S+)", text)
    return (found.group(1), found.group(2)) if found else None


async def apply_migrations(con) -> list[str]:
    """Runs every file in migrations/ not yet in schema_migrations, each in
    its own transaction, and returns their names."""
    await con.execute(
        """CREATE TABLE IF NOT EXISTS public.schema_migrations (
               version    varchar(200) PRIMARY KEY,
               applied_at timestamp NOT NULL DEFAULT now()
           )"""
    )
    applied = {r["version"] for r in await con.fetch("SELECT version FROM public.schema_migrations")}
    ran = []
    for path in sorted(MIGRATIONS_DIR.glob("*.sql")):
        if path.name in applied:
            continue
        async with con.transaction():
            # No parameters: asyncpg sends the file as one simple query,
            # which may hold many statements.
            await con.execute(path.read_text(encoding="utf-8"))
            await con.execute("INSERT INTO public.schema_migrations (version) VALUES ($1)", path.name)
        print(f"Applied {path.name}")
        ran.append(path.name)
    return ran


async def _main(args: list[str]) -> int:
    unknown = [a for a in args if a not in ("--seed", "--remove-demo")]
    if unknown:
        print(f"Unknown option(s): {' '.join(unknown)}. Use --seed and/or --remove-demo.", file=sys.stderr)
        return 64
    wanted = (["remove_demo.sql"] if "--remove-demo" in args else []) + (["demo.sql"] if "--seed" in args else [])
    missing = [name for name in wanted if not (SEED_DIR / name).is_file()]
    if missing:
        print(f"seed/{missing[0]} isn't here: the demo data is kept on the owner's PC only, not in the "
              "repository. Nothing was changed.", file=sys.stderr)
        return 1
    try:
        settings = load_settings()
    except ConfigError as error:
        print(error, file=sys.stderr)
        return 64

    # Changing tables needs the administrator account; the server's own
    # account (app/make_app_role.py) can only read and write rows.
    con = await connect(admin_settings(settings))
    try:
        ran = len(await apply_migrations(con))
        print("Tables are up to date." if ran == 0 else f"Applied {ran} migration(s).")
        if settings.supabase:
            # A table a migration made gets the same locks as the others:
            # nothing reaches it through Supabase's public web API.
            from .supabase import lock_down
            await lock_down(con)

        if "--remove-demo" in args:
            async with con.transaction():
                await con.execute((SEED_DIR / "remove_demo.sql").read_text(encoding="utf-8"))
            print("Demo data removed (if it was there).")
        if "--seed" in args:
            async with con.transaction():
                await con.execute((SEED_DIR / "demo.sql").read_text(encoding="utf-8"))
            login = demo_login()
            print("Demo data ready." + (f" Sign in as {login[0]} / {login[1]}." if login else ""))
        if ("--remove-demo" in args or "--seed" in args) and \
                await con.fetchval("SELECT to_regclass('public.forecast_models') IS NOT NULL"):
            # The saved forecast networks learned from the sales as they were;
            # the server trains a new one at its next forecast (app/forecast.py).
            removed = await con.execute("DELETE FROM forecast_models")
            if removed != "DELETE 0":
                print("Saved forecast networks removed (they learned from the old sales); "
                      "the next forecast trains a new one.")
        return 0
    except Exception as error:  # noqa: BLE001 - reported; the transaction rolled back
        print(f"Failed: {error}", file=sys.stderr)
        print("Nothing from the failing step was kept (it runs in a transaction).", file=sys.stderr)
        return 1
    finally:
        await con.close()


if __name__ == "__main__":
    sys.exit(asyncio.run(_main(sys.argv[1:])))

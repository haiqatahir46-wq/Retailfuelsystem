"""Moves the database to Supabase, PostgreSQL in the cloud: `python -m app.supabase`.

  --check          tests the Supabase settings in .env and shows what is
                   there (tables, time zone, locks, the server's account,
                   how long a round trip takes); changes nothing
  --move           copies this PC's database into the new, empty Supabase
                   project and switches the server to it (below)
  --yes            with --move: switch .env to Supabase without asking
  --fix            finishes or repairs the set-up on Supabase (steps 4-7
                   below), e.g. if --move stopped after copying the data
  --new-password   with --fix: also gives the server's account a new password

What --move does
1. Refuses while the server or the AI agent uses this PC's database (so no
   sale is saved here during the move), and when the Supabase project
   already has the PARCO tables (so a second run can never overwrite newer
   data there).
2. Saves this PC's database with pg_dump (backups/supabase-move-<date>.dump,
   which is also a backup) and restores it into Supabase with pg_restore in
   one transaction: all of it arrives or none of it does.
3. Counts every table's rows, and reads every id counter, on both sides;
   any difference stops it.
4. Sets the Supabase database's time zone to TIME_ZONE (Asia/Karachi), so
   "today" starts at the station's midnight there too.
5. Applies the migrations this PC hadn't applied yet (python -m app.migrate).
6. Makes the server's own limited account there, parco_app, with a random
   password that goes only into .env (SUPABASE_APP_PASSWORD), like
   app/make_app_role.py does on this PC. Its password is sent to Supabase
   already hashed (SCRAM-SHA-256), never as itself. It needs pgcrypto
   (password hashes, two-step secrets, locked backups), which Supabase
   keeps in its extensions schema; if Supabase doesn't let its
   administrator share that schema, parco_app gets six small functions
   instead (schema parco_crypto), each running pgcrypto's own, that only
   parco_app may call.
7. Locks the tables (lock_down): Supabase also offers every table in the
   public schema through a web API (the "Data API") to anyone holding the
   project's public key. The server doesn't use it, so the API's roles
   (anon, authenticated) lose every right on the tables, and row level
   security is turned on for each table, with one policy that lets only
   parco_app in. python -m app.migrate does this again after each migration.
8. Switches .env to Supabase (USE_SUPABASE=true). This PC's database is left
   as it was: USE_SUPABASE=false goes back to it (without the records made
   on Supabase since).
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import re
import secrets
import statistics
import subprocess
import sys
import time
import urllib.error
import urllib.request
from dataclasses import replace
from datetime import datetime
from pathlib import Path

import asyncpg

from .backup import BACKUP_DIR, find_tool, tool_env
from .config import SUPABASE_APP_ROLE, ConfigError, Settings, admin_settings, load_settings, supabase_login
from .db import WrongTimeZone, connect
from .ensure_keys import set_env_value
from .migrate import apply_migrations

API_ROLES = ("anon", "authenticated")   # the roles Supabase's web API signs in as
POLICY = "parco_app_all"


class SetupProblem(Exception):
    """Something in Supabase that the set-up can't put right itself."""


# pg_roles' columns for the powers parco_app mustn't have, and their SQL names.
POWERS = {"rolsuper": "SUPERUSER", "rolcreatedb": "CREATEDB", "rolcreaterole": "CREATEROLE",
          "rolreplication": "REPLICATION", "rolbypassrls": "BYPASSRLS"}


def _ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


# ---- Pieces that need no database (tested in tests/test_supabase.py) ----------------

def scram_verifier(password: str, *, salt: bytes | None = None, iterations: int = 4096) -> str:
    """The password the way PostgreSQL stores it (SCRAM-SHA-256, RFC 5802 /
    7677), so the SQL that sets it never holds the password itself."""
    salt = salt if salt is not None else secrets.token_bytes(16)
    salted = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    client_key = hmac.new(salted, b"Client Key", hashlib.sha256).digest()
    stored_key = hashlib.sha256(client_key).digest()
    server_key = hmac.new(salted, b"Server Key", hashlib.sha256).digest()

    def b64(data: bytes) -> str:
        return base64.b64encode(data).decode("ascii")

    return f"SCRAM-SHA-256${iterations}:{b64(salt)}${b64(stored_key)}:{b64(server_key)}"


def restore_list(listing: str) -> str:
    """pg_restore's table of contents (from --list) without the entries
    Supabase has already or won't take from us: extensions (pgcrypto is
    there already) and the public schema itself."""
    skip = ("EXTENSION ", "COMMENT - EXTENSION ", "SCHEMA - public", "COMMENT - SCHEMA public")
    kept = []
    for line in listing.splitlines():
        entry = re.match(r"\s*\d+;\s*\d+\s+\d+\s+(.*)$", line)
        if entry and entry.group(1).startswith(skip):
            continue
        kept.append(line)
    return "\n".join(kept) + "\n"


def lock_down_statements(tables: list[str], *, app_role: str | None, api_roles: list[str]) -> list[str]:
    """The SQL that locks the public schema's tables (step 7 above)."""
    out = []
    if api_roles:
        who = ", ".join(api_roles)
        for kind in ("TABLES", "SEQUENCES", "FUNCTIONS"):
            out.append(f"REVOKE ALL ON ALL {kind} IN SCHEMA public FROM {who}")
            # Supabase grants new tables to the API roles by default: not ours.
            out.append(f"ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON {kind} FROM {who}")
    # Every role may call a function unless that is taken away (PUBLIC).
    out.append("REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA public FROM PUBLIC")
    if app_role:
        out.append(f"GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA public TO {app_role}")
    for table in tables:
        name = f"public.{_ident(table)}"
        out.append(f"ALTER TABLE {name} ENABLE ROW LEVEL SECURITY")
        if app_role:
            out.append(f"DROP POLICY IF EXISTS {POLICY} ON {name}")
            out.append(f"CREATE POLICY {POLICY} ON {name} FOR ALL TO {app_role} USING (true) WITH CHECK (true)")
    return out


def app_role_statements(database: str, *, extension_schema: str | None) -> list[str]:
    """parco_app's rights: rows only, like app/make_app_role.py on this PC.
    extension_schema is where pgcrypto is (Supabase: extensions)."""
    role = SUPABASE_APP_ROLE
    out = [
        f"GRANT CONNECT ON DATABASE {database} TO {role}",
        f"GRANT USAGE ON SCHEMA public TO {role}",
        f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {role}",
        f"GRANT USAGE, SELECT, UPDATE ON ALL SEQUENCES IN SCHEMA public TO {role}",
        # Only migrations record migrations.
        f"REVOKE INSERT, UPDATE, DELETE ON public.schema_migrations FROM {role}",
        # Tables and counters that later migrations make get the same rights.
        f"ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {role}",
        f"ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE, SELECT, UPDATE ON SEQUENCES TO {role}",
    ]
    if extension_schema and extension_schema != "public":
        # PostgreSQL ignores this (with only a warning) when the administrator
        # may use the schema but not share it; set_up_app_role checks.
        out.append(f"GRANT USAGE ON SCHEMA {_ident(extension_schema)} TO {role}")
    return out


# When Supabase doesn't let its administrator share the extensions schema
# (the way its auth schema can't be shared), parco_app reaches pgcrypto
# through these: one small function each, owned by the administrator, that
# runs pgcrypto's function of the same name and nothing else. They are the
# pgcrypto functions the server calls (app/store.py, app/backup.py), with
# pgcrypto's own argument types, result and volatility.
CRYPTO_SCHEMA = "parco_crypto"
CRYPTO_FUNCTIONS = (
    ("crypt", "text, text", "text", "IMMUTABLE"),
    ("gen_salt", "text", "text", "VOLATILE"),
    ("pgp_sym_encrypt", "text, text", "bytea", "VOLATILE"),
    ("pgp_sym_decrypt", "bytea, text", "text", "IMMUTABLE"),
    ("pgp_sym_encrypt_bytea", "bytea, text, text", "bytea", "VOLATILE"),
    ("pgp_sym_decrypt_bytea", "bytea, text", "bytea", "IMMUTABLE"),
)


def crypto_function_statements(extension_schema: str) -> list[str]:
    """The SQL that makes the CRYPTO_SCHEMA functions. SECURITY DEFINER runs
    each as its owner, who may use pgcrypto; search_path = '' and the
    schema-qualified call mean nothing parco_app makes can stand in for it.
    Only parco_app may call them."""
    role, schema, ext = SUPABASE_APP_ROLE, CRYPTO_SCHEMA, _ident(extension_schema)
    out = [f"CREATE SCHEMA IF NOT EXISTS {schema}",
           f"REVOKE ALL ON SCHEMA {schema} FROM PUBLIC",
           f"GRANT USAGE ON SCHEMA {schema} TO {role}"]
    for name, args, result, volatility in CRYPTO_FUNCTIONS:
        params = ", ".join(f"${i}" for i in range(1, args.count(",") + 2))
        signature = f"{schema}.{name}({args})"
        out += [f"CREATE OR REPLACE FUNCTION {signature} RETURNS {result} LANGUAGE sql {volatility} STRICT "
                f"SECURITY DEFINER SET search_path = '' AS $fn$ SELECT {ext}.{name}({params}) $fn$",
                f"REVOKE ALL ON FUNCTION {signature} FROM PUBLIC",
                f"GRANT EXECUTE ON FUNCTION {signature} TO {role}"]
    return out


def search_path_statement(extension_schema: str | None, *, direct: bool) -> str:
    """Where parco_app finds pgcrypto: its own schema (direct), else CRYPTO_SCHEMA."""
    path = '"$user", public'
    if extension_schema and extension_schema != "public":
        path += f", {_ident(extension_schema)}" if direct else f", {CRYPTO_SCHEMA}"
    return f"ALTER ROLE {SUPABASE_APP_ROLE} SET search_path = {path}"


def pg_major(tool: Path) -> int:
    """18 for "pg_dump (PostgreSQL) 18.6"."""
    out = subprocess.run([str(tool), "--version"], capture_output=True, text=True).stdout
    found = re.search(r"\)\s*(\d+)", out)
    return int(found.group(1)) if found else 0


# ---- Steps that use the databases ----------------------------------------------------

async def public_tables(con: asyncpg.Connection) -> list[str]:
    return [r["tablename"] for r in await con.fetch(
        "SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY tablename")]


async def table_counts(con: asyncpg.Connection) -> dict[str, int]:
    return {t: await con.fetchval(f"SELECT count(*) FROM public.{_ident(t)}") for t in await public_tables(con)}


async def id_counters(con: asyncpg.Connection) -> dict[str, int | None]:
    return {r["sequencename"]: r["last_value"] for r in await con.fetch(
        "SELECT sequencename, last_value FROM pg_sequences WHERE schemaname = 'public' ORDER BY sequencename")}


async def lock_down(con: asyncpg.Connection) -> int:
    """Locks every table in the public schema (step 7); returns how many."""
    roles = {r["rolname"] for r in await con.fetch(
        "SELECT rolname FROM pg_roles WHERE rolname = ANY($1::text[])", [*API_ROLES, SUPABASE_APP_ROLE])}
    tables = await public_tables(con)
    statements = lock_down_statements(tables, app_role=SUPABASE_APP_ROLE if SUPABASE_APP_ROLE in roles else None,
                                      api_roles=[r for r in API_ROLES if r in roles])
    async with con.transaction():
        for statement in statements:
            await con.execute(statement)
    print(f"Locked {len(tables)} tables: row level security on, only {SUPABASE_APP_ROLE} let in, "
          f"no rights for Supabase's web API roles.")
    return len(tables)


async def set_time_zone(con: asyncpg.Connection, zone: str) -> None:
    database = await con.fetchval("SELECT quote_ident(current_database())")
    literal = await con.fetchval("SELECT quote_literal($1)", zone)
    await con.execute(f"ALTER DATABASE {database} SET timezone TO {literal}")
    print(f"Time zone of the database set to {zone}.")


async def pgcrypto_schema(con: asyncpg.Connection) -> str | None:
    return await con.fetchval("SELECT n.nspname FROM pg_extension e JOIN pg_namespace n ON n.oid = e.extnamespace "
                              "WHERE e.extname = 'pgcrypto'")


async def set_up_app_role(con: asyncpg.Connection, password: str | None) -> None:
    """Makes parco_app (or applies its rights again). password None keeps its password."""
    role = SUPABASE_APP_ROLE
    exists = bool(await con.fetchval("SELECT 1 FROM pg_roles WHERE rolname = $1", role))
    if not exists and password is None:
        raise ValueError("A new account needs a password.")
    database = await con.fetchval("SELECT quote_ident(current_database())")
    extension_schema = await pgcrypto_schema(con)
    async with con.transaction():
        verifier = (await con.fetchval("SELECT quote_literal($1)", scram_verifier(password))
                    if password is not None else None)
        if not exists:
            await con.execute(f"CREATE ROLE {role} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION "
                              f"NOBYPASSRLS PASSWORD {verifier}")
        else:
            # Only a superuser may even name SUPERUSER, REPLICATION or BYPASSRLS
            # in ALTER ROLE (Supabase's postgres isn't one), so they are checked below.
            await con.execute(f"ALTER ROLE {role} LOGIN" + (f" PASSWORD {verifier}" if verifier else ""))
        powers = await con.fetchrow("SELECT rolsuper, rolcreatedb, rolcreaterole, rolreplication, rolbypassrls "
                                    "FROM pg_roles WHERE rolname = $1", role)
        extra = [POWERS[name] for name, on in powers.items() if on]
        if extra:
            raise SetupProblem(f"{role} already exists in Supabase with powers it mustn't have ({', '.join(extra)}). "
                               f"Remove them in Supabase's SQL editor (ALTER ROLE {role} NO{' NO'.join(extra)}), "
                               "or ask for help.")
        for statement in app_role_statements(database, extension_schema=extension_schema):
            await con.execute(statement)
        # Did the grant on pgcrypto's schema take? If not, CRYPTO_SCHEMA.
        direct = extension_schema in (None, "public") or bool(await con.fetchval(
            "SELECT has_schema_privilege($1, $2, 'USAGE')", role, extension_schema))
        if not direct:
            for statement in crypto_function_statements(extension_schema):
                await con.execute(statement)
        await con.execute(search_path_statement(extension_schema, direct=direct))
    print(f"The server's own account {role} is {'ready' if exists else 'made'}: it can read and write rows, "
          f"but can't change tables.")
    if not direct:
        print(f"Supabase doesn't let its administrator share the {extension_schema} schema, so {role} uses "
              f"pgcrypto through {len(CRYPTO_FUNCTIONS)} functions in the {CRYPTO_SCHEMA} schema that only it may call.")


SIGN_IN_FAILED = "it couldn't sign in"


async def test_app_login(app: Settings, *, attempts: int = 6, wait: float = 10.0) -> str | None:
    """None when parco_app signs in, reads, uses pgcrypto (password hashes,
    two-step secrets, locked backups), has the right time zone and can't
    make a table; otherwise why not. Supabase's pooler can take a little
    while to see a new password, so a refused sign-in is tried again a few
    times (only that: nothing else gets better by waiting)."""
    problem = SIGN_IN_FAILED
    for attempt in range(attempts):
        if attempt:
            await asyncio.sleep(wait)
        try:
            con = await connect(app)
        except WrongTimeZone as error:
            return str(error)
        except (asyncpg.PostgresError, OSError) as error:
            problem = f"{SIGN_IN_FAILED} ({type(error).__name__}: {error})"
            continue
        try:
            await con.fetchval("SELECT count(*) FROM users")
            if not await con.fetchval("SELECT crypt('x', gen_salt('bf')) IS NOT NULL"):
                return "pgcrypto didn't work for it"
            if await con.fetchval("SELECT pgp_sym_decrypt(pgp_sym_encrypt('x', 'k'), 'k')") != "x" or \
                    await con.fetchval("SELECT pgp_sym_decrypt_bytea(pgp_sym_encrypt_bytea('\\x01'::bytea, 'k', "
                                       "'cipher-algo=aes256'), 'k')") != b"\x01":
                return "pgcrypto's encryption didn't work for it"
            try:
                await con.execute("CREATE TABLE public.parco_app_must_not_create (x int)")
                await con.execute("DROP TABLE public.parco_app_must_not_create")
                return f"{SUPABASE_APP_ROLE} could make a table, so it isn't limited"
            except asyncpg.InsufficientPrivilegeError:
                return None
        except asyncpg.PostgresError as error:
            return f"it signed in, but {type(error).__name__}: {error}"
        finally:
            await con.close()
    return problem


async def finish_setup(cloud: Settings, *, new_password: bool) -> bool:
    """Steps 4-7, then a test of the server's account. True when it all works."""
    admin = admin_settings(cloud)
    con = await connect(admin, check_zone=False)
    try:
        await set_time_zone(con, cloud.time_zone)
        ran = await apply_migrations(con)
        print("Migrations: up to date." if not ran else f"Migrations: applied {len(ran)}.")
        exists = bool(await con.fetchval("SELECT 1 FROM pg_roles WHERE rolname = $1", SUPABASE_APP_ROLE))
        in_env = cloud.db_user != admin.db_user        # SUPABASE_APP_PASSWORD is set
        password = secrets.token_hex(24) if new_password or not exists or not in_env else None
        await set_up_app_role(con, password)
        await lock_down(con)
    finally:
        await con.close()
    if password is not None:
        set_env_value("SUPABASE_APP_PASSWORD", password,
                      f"The password of {SUPABASE_APP_ROLE}, the server's own account in Supabase "
                      "(random, made by app/supabase.py).")
    app_password = password if password is not None else cloud.db_password
    app = replace(admin, db_user=supabase_login(SUPABASE_APP_ROLE, admin.db_user), db_password=app_password,
                  db_admin_user="", db_admin_password="")
    problem = await test_app_login(app)
    if problem:
        then = ("Supabase can take a minute to see a new password: wait, then run python -m app.supabase --check"
                if problem.startswith(SIGN_IN_FAILED) else
                "Run python -m app.supabase --fix once more; if it says the same, ask for help")
        print(f"The server's account doesn't work yet: {problem}. {then}.")
        return False
    print(f"Tested: the server signs in to Supabase as {SUPABASE_APP_ROLE}.")
    return True


def server_answers(port: int) -> bool:
    try:
        urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=2)  # noqa: S310 - our own server
        return True
    except urllib.error.HTTPError:
        return True        # it answered, just not "healthy"
    except OSError:
        return False


async def move(*, switch: bool | None) -> int:
    try:
        local = load_settings(supabase=False)
        cloud = load_settings(supabase=True)
    except ConfigError as error:
        print(error, file=sys.stderr)
        return 64
    local_admin, cloud_admin = admin_settings(local), admin_settings(cloud)
    pg_dump, pg_restore = find_tool("pg_dump"), find_tool("pg_restore")
    if not pg_dump or not pg_restore:
        print("pg_dump wasn't found. It comes with PostgreSQL (C:\\Program Files\\PostgreSQL\\<version>\\bin).",
              file=sys.stderr)
        return 1

    # 1. Nothing may be writing to this PC's database, and Supabase must be empty.
    if server_answers(local.server_port):
        print(f"The server is running (port {local.server_port}). Close its window first, so no sale is saved "
              "on this PC during the move. Close the AI agent's window too.", file=sys.stderr)
        return 1
    src = await connect(local_admin)
    try:
        others = await src.fetchval(
            """SELECT count(*) FROM pg_stat_activity
               WHERE datname = current_database() AND pid <> pg_backend_pid()
                 AND application_name IN ('parco_fuel_backend', 'parco_audit')""")
        if others:
            print(f"{others} other PARCO program(s) are still connected to this PC's database (the AI agent "
                  "or the server). Close them first.", file=sys.stderr)
            return 1
    finally:
        await src.close()
    dst = await connect(cloud_admin, check_zone=False)
    try:
        version = await dst.fetchval("SHOW server_version")
        if await dst.fetchval("SELECT to_regclass('public.stations') IS NOT NULL"):
            print("The Supabase project already has the PARCO tables, so nothing was copied (that could "
                  "overwrite newer records). To finish its set-up: python -m app.supabase --fix", file=sys.stderr)
            return 1
        if not await dst.fetchval("SELECT 1 FROM pg_extension WHERE extname = 'pgcrypto'"):
            await dst.execute("CREATE SCHEMA IF NOT EXISTS extensions")
            await dst.execute("CREATE EXTENSION pgcrypto WITH SCHEMA extensions")
            print("Turned on pgcrypto in Supabase (passwords are hashed with it).")
        try:
            await dst.fetchval("SELECT crypt('x', gen_salt('bf'))")   # reachable for the administrator
        except asyncpg.UndefinedFunctionError:
            print("pgcrypto is on in Supabase, but not reachable for the administrator (its search_path). "
                  "Nothing was copied.", file=sys.stderr)
            return 1
    finally:
        await dst.close()
    print(f"Supabase answers (PostgreSQL {version}) and is empty. Copying ...")

    # 2. pg_dump here, pg_restore there, in one transaction.
    BACKUP_DIR.mkdir(exist_ok=True)
    dump = BACKUP_DIR / f"supabase-move-{datetime.now():%Y-%m-%d_%H%M}.dump"
    dumped = subprocess.run(
        [str(pg_dump), "--format=custom", f"--file={dump}", "--schema=public", "--no-owner", "--no-privileges",
         *(["--no-statistics"] if pg_major(pg_dump) >= 18 else []),
         "--host", local_admin.db_host, "--port", str(local_admin.db_port), "--username", local_admin.db_user,
         "--no-password", local_admin.db_name],
        env=tool_env(local_admin), capture_output=True, text=True)
    if dumped.returncode != 0:
        dump.unlink(missing_ok=True)
        print(f"pg_dump failed: {dumped.stderr.strip()}", file=sys.stderr)
        return 1
    listed = subprocess.run([str(pg_restore), "--list", str(dump)], capture_output=True, text=True)
    if listed.returncode != 0:
        print(f"The saved copy couldn't be read back: {listed.stderr.strip()}", file=sys.stderr)
        return 1
    list_file = dump.with_suffix(".list")
    list_file.write_text(restore_list(listed.stdout), encoding="utf-8")
    try:
        restored = subprocess.run(
            [str(pg_restore), "--no-owner", "--no-privileges", "--single-transaction", "--exit-on-error",
             f"--use-list={list_file}", "--host", cloud_admin.db_host, "--port", str(cloud_admin.db_port),
             "--username", cloud_admin.db_user, "--no-password", f"--dbname={cloud_admin.db_name}", str(dump)],
            env=tool_env(cloud_admin), capture_output=True, text=True)
    finally:
        list_file.unlink(missing_ok=True)
    if restored.returncode != 0:
        print(f"Copying into Supabase failed, so nothing was kept there (one transaction): "
              f"{restored.stderr.strip()}", file=sys.stderr)
        return 1

    # 3. Every row and every id counter arrived.
    src, dst = await connect(local_admin), await connect(cloud_admin, check_zone=False)
    try:
        here, there = await table_counts(src), await table_counts(dst)
        counters_here, counters_there = await id_counters(src), await id_counters(dst)
    finally:
        await src.close()
        await dst.close()
    wrong = [t for t in here if there.get(t) != here[t]]
    wrong += [f"counter {s}" for s in counters_here if counters_there.get(s) != counters_here[s]]
    if wrong:
        print(f"The copy in Supabase doesn't match this PC's database: {', '.join(wrong)}. Don't switch; "
              "ask for help.", file=sys.stderr)
        return 1
    print(f"Copied and checked: {len(here)} tables, {sum(here.values()):,} rows, {len(counters_here)} id "
          f"counters, all the same as on this PC. (Saved here too: {dump.name})")

    # 4-7.
    if not await _finish(cloud, new_password=False):
        return 1

    # 8.
    if switch is None:
        answer = input("\nSwitch the server to Supabase now? [Y/n] ").strip().lower()
        switch = answer in ("", "y", "yes")
    if switch:
        set_env_value("USE_SUPABASE", "true", "The database: true = Supabase (SUPABASE_DB_*), false = this PC's "
                                              "PostgreSQL (DB_*). See README.md.")
        print("\nDone: .env now says USE_SUPABASE=true. Start the server (start_server.bat): it uses Supabase.\n"
              "This PC's database is still here, unchanged; USE_SUPABASE=false goes back to it.")
    else:
        print("\nNot switched. When you're ready, set USE_SUPABASE=true in .env and restart the server.")
    return 0


async def check() -> int:
    try:
        cloud = load_settings(supabase=True)
    except ConfigError as error:
        print(error, file=sys.stderr)
        return 64
    admin = admin_settings(cloud)
    using = load_settings().supabase
    print(f"Supabase: {admin.db_host}:{admin.db_port}/{admin.db_name} as {admin.db_user} "
          f"(the server uses {'Supabase' if using else 'this PC'}{'' if using else '; USE_SUPABASE=false'}).")
    try:
        con = await connect(admin, check_zone=False)
    except Exception as error:  # noqa: BLE001 - reported, with what to check
        print(f"Could NOT connect: {error}")
        print("Check SUPABASE_DB_HOST, SUPABASE_DB_USER (postgres.<project ref>) and SUPABASE_DB_PASSWORD in .env "
              "against the project's Connect panel (Session pooler).")
        return 1
    try:
        timings = []
        for _ in range(5):
            started = time.perf_counter()
            await con.fetchval("SELECT 1")
            timings.append((time.perf_counter() - started) * 1000)
        print(f"Connected: PostgreSQL {await con.fetchval('SHOW server_version')}, a round trip takes about "
              f"{statistics.median(timings):.0f} ms.")
        zone = await con.fetchval("SELECT current_setting('TimeZone')")
        print(f"Time zone: {zone}" + ("" if zone == cloud.time_zone else f"  <- should be {cloud.time_zone}: "
                                                                         "run python -m app.supabase --fix"))
        where = await con.fetchval("SELECT n.nspname FROM pg_extension e JOIN pg_namespace n "
                                   "ON n.oid = e.extnamespace WHERE e.extname = 'pgcrypto'")
        print(f"pgcrypto: {'in schema ' + where if where else 'not turned on (--move turns it on)'}")
        tables = await public_tables(con)
        if "stations" not in tables:
            print(f"PARCO tables: not there yet ({len(tables)} tables in public). Next: python -m app.supabase --move")
            return 0
        rows = await con.fetch(
            "SELECT c.relname, c.relrowsecurity FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = 'public' AND c.relkind = 'r' ORDER BY c.relname")
        open_rls = [r["relname"] for r in rows if not r["relrowsecurity"]]
        roles = {r["rolname"] for r in await con.fetch("SELECT rolname FROM pg_roles WHERE rolname = ANY($1::text[])",
                                                       [*API_ROLES, SUPABASE_APP_ROLE])}
        exposed = []
        for role in (r for r in API_ROLES if r in roles):
            exposed += [f"{t} ({role})" for t in tables if await con.fetchval(
                "SELECT has_table_privilege($1, $2, 'SELECT,INSERT,UPDATE,DELETE')", role, f"public.{_ident(t)}")]
        counts = {t: await con.fetchval(f"SELECT count(*) FROM public.{_ident(t)}") for t in
                  ("users", "stations", "sales") if t in tables}
        print(f"PARCO tables: {len(tables)}; " + ", ".join(f"{n:,} {t}" for t, n in counts.items()))
        if SUPABASE_APP_ROLE in roles and where and where != "public":
            shared = await con.fetchval("SELECT has_schema_privilege($1, $2, 'USAGE')", SUPABASE_APP_ROLE, where)
            print(f"pgcrypto for {SUPABASE_APP_ROLE}: " + (f"directly, in schema {where}" if shared else
                                                          f"through the functions in schema {CRYPTO_SCHEMA}"))
        print("Locks: " + ("every table has row level security" if not open_rls else
                           f"NO row level security on {', '.join(open_rls)} (run --fix)"))
        print("Web API roles: " + ("no rights on any table" if not exposed else
                                   f"CAN reach {', '.join(exposed)} (run --fix)"))
    finally:
        await con.close()
    if SUPABASE_APP_ROLE not in roles:
        print(f"The server's account {SUPABASE_APP_ROLE}: not made yet (run --fix).")
        return 1
    if cloud.db_user == admin.db_user:
        print(f"The server's account {SUPABASE_APP_ROLE}: no password in .env (SUPABASE_APP_PASSWORD); "
              "run --fix --new-password.")
        return 1
    problem = await test_app_login(cloud, attempts=1)
    print(f"The server's account {SUPABASE_APP_ROLE}: " + ("signs in and works." if problem is None else problem))
    return 0 if problem is None and not open_rls and not exposed and zone == cloud.time_zone else 1


async def fix(*, new_password: bool) -> int:
    try:
        cloud = load_settings(supabase=True)
    except ConfigError as error:
        print(error, file=sys.stderr)
        return 64
    con = await connect(admin_settings(cloud), check_zone=False)
    try:
        if not await con.fetchval("SELECT to_regclass('public.stations') IS NOT NULL"):
            print("The Supabase project has no PARCO tables yet: run python -m app.supabase --move first.",
                  file=sys.stderr)
            return 1
    finally:
        await con.close()
    return 0 if await _finish(cloud, new_password=new_password) else 1


async def _finish(cloud: Settings, *, new_password: bool) -> bool:
    """finish_setup, with a failure explained rather than shown as a traceback."""
    try:
        return await finish_setup(cloud, new_password=new_password)
    except (asyncpg.PostgresError, SetupProblem) as error:
        what = str(error) if isinstance(error, SetupProblem) else f"{type(error).__name__}: {error}"
        sys.stdout.flush()      # what was done so far, before why it stopped
        print(f"Setting up Supabase stopped: {what}\nThe data that was copied is safe there. Once the cause is "
              "fixed, run: python -m app.supabase --fix", file=sys.stderr, flush=True)
        return False


def main(args: list[str]) -> int:
    if args in (["--check"],):
        return asyncio.run(check())
    if args and args[0] == "--move" and set(args[1:]) <= {"--yes"}:
        return asyncio.run(move(switch=True if "--yes" in args else None))
    if args and args[0] == "--fix" and set(args[1:]) <= {"--new-password"}:
        return asyncio.run(fix(new_password="--new-password" in args))
    print(__doc__)
    return 64


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

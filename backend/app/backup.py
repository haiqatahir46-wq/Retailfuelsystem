"""Backs up the PostgreSQL database: `python -m app.backup` (or backup_db.bat).

1. Saves backups/<database>-<date>_<time>.dump with PostgreSQL's own pg_dump,
   in its compressed "custom" format: every table, row, index, rule and the
   migration list.
2. Reads it back with pg_restore --list, so a broken file is never kept.
3. Copies it off this PC, locked: <copy folder>/<same name>.dump.pgp,
   encrypted with AES-256 and the backup password (OpenPGP format, through
   the database's own pgcrypto). The copy folder is BACKUP_COPY_DIR in .env,
   or "PARCO backups" in your OneDrive folder; OneDrive uploads it to the
   cloud. A copy is never written without the password, so nothing readable
   leaves this PC.
4. Keeps the newest KEEP backups in each place (older ones are deleted).

The backup password is BACKUP_PASSWORD in .env. The first time you run
backup_db.bat, it asks you to choose one. WRITE IT DOWN somewhere other than
this PC: without it nobody, you included, can open a locked copy.

  --ask                may ask for a backup password if there is none yet
                       (backup_db.bat passes it; nothing else ever asks)
  --scheduled          the daily run (Windows Task Scheduler): writes its
                       result to backups/backup.log
  --schedule HH:MM     sets up that daily run at HH:MM (default 21:00)
  --set-password       chooses a new backup password (copies made before
                       keep the old one)
  --unlock FILE.pgp    turns a locked copy back into a .dump (asks for the
                       password, or uses the one in .env)

Restore a .dump (this replaces what is in the database, so stop the server):

  pg_restore --clean --if-exists -h localhost -U postgres -d fuelmanagementsystemdb backups\\<file>.dump
"""
from __future__ import annotations

import asyncio
import getpass
import os
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import asyncpg

from .config import ENV_FILE, PROJECT_DIR, ConfigError, Settings, admin_settings, load_settings, read_env_file
from .db import connect
from .ensure_keys import set_env_value

BACKUP_DIR = PROJECT_DIR / "backups"
LOG_FILE = BACKUP_DIR / "backup.log"
KEEP = 14
MIN_PASSWORD = 10
TASK_NAME = "PARCO database backup"


def find_tool(name: str) -> Path | None:
    """pg_dump / pg_restore: from PATH, else the newest PostgreSQL install in
    Program Files (the Windows installer doesn't add itself to PATH)."""
    on_path = shutil.which(name)
    if on_path:
        return Path(on_path)
    installs = sorted(
        Path(os.environ.get("ProgramFiles", r"C:\Program Files"), "PostgreSQL").glob(f"*/bin/{name}.exe"),
        key=lambda p: int(p.parent.parent.name) if p.parent.parent.name.isdecimal() else 0,
    )
    return installs[-1] if installs else None


def tool_env(settings: Settings) -> dict[str, str]:
    """The password goes to pg_dump through its environment, never on the
    command line (other programs can read a command line) or in any output."""
    return {**os.environ, "PGPASSWORD": settings.db_password,
            "PGSSLMODE": "require" if settings.db_ssl else "disable"}


def env_value(name: str) -> str:
    return ({**read_env_file(ENV_FILE), **os.environ}.get(name) or "").strip()


def copy_dir() -> Path | None:
    """Where locked copies go: BACKUP_COPY_DIR, else OneDrive's "PARCO backups"."""
    chosen = env_value("BACKUP_COPY_DIR")
    if chosen:
        return Path(chosen)
    onedrive = os.environ.get("OneDrive")
    return Path(onedrive, "PARCO backups") if onedrive else None


def old_files(folder: Path, pattern: str, keep: int = KEEP) -> list[Path]:
    """Files matching this tool's own naming beyond the newest `keep`, oldest
    first, so nothing else in the folder is ever touched."""
    mine = sorted(folder.glob(pattern))
    return mine[:-keep] if len(mine) > keep else []


async def pgp(settings: Settings, data: bytes, password: str, *, lock: bool) -> bytes:
    """AES-256 OpenPGP encryption (or decryption) by the database's pgcrypto.
    The result opens with pgcrypto or any OpenPGP tool, such as GnuPG."""
    con: asyncpg.Connection = await connect(settings)
    try:
        if lock:
            return await con.fetchval(
                "SELECT pgp_sym_encrypt_bytea($1, $2, 'cipher-algo=aes256, compress-algo=0, s2k-mode=3')",
                data, password)
        return await con.fetchval("SELECT pgp_sym_decrypt_bytea($1, $2)", data, password)
    finally:
        await con.close()


def ask_new_password() -> str | None:
    print("Choose a password that locks the backup copies kept off this PC.")
    print(f"At least {MIN_PASSWORD} characters. WRITE IT DOWN somewhere other than this PC:")
    print("without it, nobody (you included) can open a copy.")
    first = getpass.getpass("Backup password: ")
    if len(first) < MIN_PASSWORD or first != first.strip():
        print(f"It must be at least {MIN_PASSWORD} characters, with no space at either end. Nothing changed.")
        return None
    if getpass.getpass("Type it again: ") != first:
        print("The two don't match. Nothing changed.")
        return None
    set_env_value("BACKUP_PASSWORD", first, "Locks the database backup copies kept off this PC (app/backup.py). "
                                           "Keep a written copy somewhere else.")
    print("Saved in .env.")
    return first


def log(line: str) -> None:
    BACKUP_DIR.mkdir(exist_ok=True)
    with LOG_FILE.open("a", encoding="utf-8") as f:
        f.write(f"{datetime.now():%Y-%m-%d %H:%M} {line}\n")


async def back_up(settings: Settings, *, interactive: bool) -> tuple[bool, str]:
    pg_dump, pg_restore = find_tool("pg_dump"), find_tool("pg_restore")
    if not pg_dump or not pg_restore:
        return False, "pg_dump wasn't found. It comes with PostgreSQL (C:\\Program Files\\PostgreSQL\\<version>\\bin)."

    BACKUP_DIR.mkdir(exist_ok=True)
    target = BACKUP_DIR / f"{settings.db_name}-{datetime.now():%Y-%m-%d_%H%M}.dump"
    partial = target.with_suffix(".partial")
    admin = admin_settings(settings)  # the account that owns every table, so nothing is left out
    dumped = subprocess.run(
        [str(pg_dump), "--format=custom", f"--file={partial}", "--host", admin.db_host,
         "--port", str(admin.db_port), "--username", admin.db_user, "--no-password", admin.db_name],
        env=tool_env(admin), capture_output=True, text=True)
    if dumped.returncode != 0:
        partial.unlink(missing_ok=True)
        return False, f"Backup failed: {dumped.stderr.strip()}"

    # Read it back: a file pg_restore can't list is no backup.
    listed = subprocess.run([str(pg_restore), "--list", str(partial)], capture_output=True, text=True)
    tables = sum(1 for line in listed.stdout.splitlines() if " TABLE DATA " in line)
    if listed.returncode != 0 or tables == 0:
        partial.unlink(missing_ok=True)
        return False, f"The backup file couldn't be read back, so it was deleted. {listed.stderr.strip()}"
    partial.replace(target)
    for old in old_files(BACKUP_DIR, f"{settings.db_name}-????-??-??_????.dump"):
        old.unlink()
    report = f"Saved {target.name} ({target.stat().st_size / 1024:,.0f} KB, {tables} tables), checked."

    # The locked copy off this PC.
    folder = copy_dir()
    password = env_value("BACKUP_PASSWORD")
    if folder is None:
        return True, report + " No copy off this PC: set BACKUP_COPY_DIR in .env (no OneDrive folder found)."
    if not password and interactive:
        password = ask_new_password() or ""
    if not password:
        return True, report + (" NOT copied off this PC: there is no backup password yet. Double-click "
                               "backup_db.bat once to choose one.")
    folder.mkdir(parents=True, exist_ok=True)
    locked = await pgp(settings, target.read_bytes(), password, lock=True)
    if await pgp(settings, locked, password, lock=False) != target.read_bytes():
        return False, report + " The locked copy didn't unlock to the same file, so it wasn't saved."
    copy = folder / f"{target.name}.pgp"
    copy.write_bytes(locked)
    for old in old_files(folder, f"{settings.db_name}-????-??-??_????.dump.pgp"):
        old.unlink()
    return True, report + f" Locked copy (checked: it unlocks) in {folder}."


async def unlock(settings: Settings, file: Path) -> int:
    password = env_value("BACKUP_PASSWORD") or getpass.getpass("Backup password: ")
    try:
        data = await pgp(settings, file.read_bytes(), password, lock=False)
    except asyncpg.PostgresError:
        print("That password doesn't open this file (or the file isn't a locked backup).", file=sys.stderr)
        return 1
    out = file.with_suffix("") if file.suffix == ".pgp" else file.with_name(file.name + ".dump")
    out.write_bytes(data)
    print(f"Unlocked: {out}")
    return 0


def schedule(at: str) -> int:
    """A daily Windows task, as this user, that runs even if the PC was off at
    that time (it starts at the next chance). Shows no window."""
    pythonw = PROJECT_DIR / ".venv" / "Scripts" / "pythonw.exe"
    script = (
        f"$a = New-ScheduledTaskAction -Execute '{pythonw}' -Argument '-m app.backup --scheduled' "
        f"-WorkingDirectory '{PROJECT_DIR}'; "
        f"$t = New-ScheduledTaskTrigger -Daily -At '{at}'; "
        "$s = New-ScheduledTaskSettingsSet -StartWhenAvailable -DontStopIfGoingOnBatteries -AllowStartIfOnBatteries "
        "-ExecutionTimeLimit (New-TimeSpan -Minutes 30); "
        f"Register-ScheduledTask -TaskName '{TASK_NAME}' -Action $a -Trigger $t -Settings $s "
        "-Description 'Backs up the PARCO database (app/backup.py) and locks a copy off this PC.' -Force | Out-Null")
    done = subprocess.run(["powershell", "-NoProfile", "-Command", script], capture_output=True, text=True)
    if done.returncode != 0:
        print(f"Couldn't set up the daily backup: {done.stderr.strip()}", file=sys.stderr)
        return 1
    print(f"Daily backup set up: every day at {at} (or at the next chance if the PC was off), "
          f"as the Windows task \"{TASK_NAME}\". Results go to {LOG_FILE}.")
    return 0


def main(args: list[str]) -> int:
    try:
        settings = load_settings()
    except ConfigError as error:
        print(error, file=sys.stderr)
        return 64
    if args[:1] == ["--set-password"]:
        return 0 if ask_new_password() else 1
    if args[:1] == ["--unlock"] and len(args) == 2:
        return asyncio.run(unlock(settings, Path(args[1])))
    if args[:1] == ["--schedule"]:
        return schedule(args[1] if len(args) > 1 else "21:00")
    if args not in ([], ["--ask"], ["--scheduled"]):
        print(__doc__)
        return 64

    if args != ["--scheduled"]:
        print(f"Backing up {settings.db_name} on {settings.db_host}:{settings.db_port} ...")
    try:
        ok, report = asyncio.run(back_up(settings, interactive=args == ["--ask"]))
    except Exception as error:  # noqa: BLE001 - the scheduled run has no window to show it in
        ok, report = False, f"Backup failed: {error}"
    log(("OK   " if ok else "FAIL ") + report)
    print(report, file=sys.stdout if ok else sys.stderr)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

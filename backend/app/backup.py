"""Backs up the PostgreSQL database: `python -m app.backup` (or backup_db.bat).

1. Saves backups/<database>-<date>_<time>.dump with PostgreSQL's own pg_dump,
   in its compressed "custom" format: every table, row, index, rule and the
   migration list.
2. Reads it back with pg_restore --list, so a broken file is never kept.
3. Copies it off this PC, locked: <same name>.dump.pgp, encrypted with
   AES-256 and the backup password (OpenPGP format, through the database's
   own pgcrypto). The copy goes to the copy folder, BACKUP_COPY_DIR in .env
   or "PARCO backups" in your OneDrive folder (OneDrive uploads it), and to
   Amazon S3 when AWS_S3_BUCKET is set (see "Amazon S3" below). A copy is
   never made without the password, so nothing readable leaves this PC.
4. Keeps the newest KEEP backups here and in the copy folder (older ones
   are deleted). In S3, a lifecycle rule on the bucket deletes old copies,
   so the backup's AWS key needs no right to delete anything.

Amazon S3 (AWS). In .env: AWS_S3_BUCKET (the bucket's name), AWS_REGION
(its region, e.g. ap-south-1), AWS_ACCESS_KEY_ID and AWS_SECRET_ACCESS_KEY
(an IAM user's key that may only put objects in that bucket), and
optionally AWS_S3_PREFIX (the folder in the bucket; parco-backups/ if
empty). Each upload carries the copy's CRC32 checksum, so S3 itself
refuses a copy that arrives damaged. backend/README.md has the steps to set
it all up.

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
  --check-s3           checks the AWS settings by putting a small test file
                       (connection-check.txt) in the bucket

Restore a .dump (this replaces what is in the database, so stop the server):

  pg_restore --clean --if-exists -h localhost -U postgres -d fuelmanagementsystemdb backups\\<file>.dump

With USE_SUPABASE=true (app/supabase.py) the backup is of the Supabase
database's own tables (the public schema), named supabase-<date>_<time>.dump.
Restore one there with SUPABASE_DB_HOST and SUPABASE_DB_USER from .env:

  pg_restore --clean --if-exists --no-owner -h <host> -U <user> -d postgres backups\\<file>.dump
"""
from __future__ import annotations

import asyncio
import getpass
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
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


def backup_label(settings: Settings) -> str:
    """The start of each backup's file name: the database's name, or
    "supabase" for the Supabase one (whose database is called postgres)."""
    return "supabase" if settings.supabase else settings.db_name


def copy_dir() -> Path | None:
    """Where locked copies go: BACKUP_COPY_DIR, else OneDrive's "PARCO backups"."""
    chosen = env_value("BACKUP_COPY_DIR")
    if chosen:
        return Path(chosen)
    onedrive = os.environ.get("OneDrive")
    return Path(onedrive, "PARCO backups") if onedrive else None


@dataclass(frozen=True)
class S3Target:
    bucket: str
    region: str
    prefix: str
    key_id: str = field(default="", repr=False)
    secret: str = field(default="", repr=False)

    def key_for(self, name: str) -> str:
        return f"{self.prefix}{name}"


class S3Problem(Exception):
    """An upload to S3 that didn't work, with a message safe to show and log."""


def s3_target() -> S3Target | None:
    """The S3 bucket from .env, or None when AWS_S3_BUCKET isn't set.
    S3Problem when it is set but the region isn't."""
    bucket = env_value("AWS_S3_BUCKET")
    if not bucket:
        return None
    region = env_value("AWS_REGION")
    if not region:
        raise S3Problem("AWS_REGION isn't set in .env: set it to the bucket's region (for example ap-south-1).")
    prefix = env_value("AWS_S3_PREFIX").strip("/")
    return S3Target(bucket=bucket, region=region, prefix=f"{prefix or 'parco-backups'}/",
                    key_id=env_value("AWS_ACCESS_KEY_ID"), secret=env_value("AWS_SECRET_ACCESS_KEY"))


def s3_client(target: S3Target):
    import boto3
    from botocore.config import Config

    # Without a key in .env, boto3 looks in its usual places (environment, ~/.aws).
    return boto3.client(
        "s3", region_name=target.region,
        aws_access_key_id=target.key_id or None, aws_secret_access_key=target.secret or None,
        config=Config(retries={"max_attempts": 5, "mode": "standard"}, connect_timeout=15, read_timeout=120),
    )


def put_in_s3(client, target: S3Target, name: str, data: bytes, content_type: str) -> str:
    """Puts data in the bucket as <prefix><name> and returns that key. S3
    checks the CRC32 checksum boto3 sends with it and refuses a copy that
    arrived damaged (it is asked for here, so no boto3 setting can turn it
    off); S3 keeps the copy encrypted at rest (SSE-S3)."""
    from botocore.exceptions import BotoCoreError, ClientError, NoCredentialsError

    key = target.key_for(name)
    try:
        client.put_object(Bucket=target.bucket, Key=key, Body=data, ChecksumAlgorithm="CRC32",
                          ServerSideEncryption="AES256", ContentType=content_type)
    except NoCredentialsError:
        raise S3Problem("there is no AWS key: set AWS_ACCESS_KEY_ID and AWS_SECRET_ACCESS_KEY in .env.") from None
    except ClientError as error:
        code = error.response.get("Error", {}).get("Code", "")
        raise S3Problem(_S3_ERRORS.get(code, f"S3 refused it ({code or 'unknown error'}).")) from None
    except BotoCoreError as error:
        raise S3Problem(f"S3 couldn't be reached ({type(error).__name__}). Check the internet connection "
                        f"and AWS_REGION.") from None
    return key


_S3_ERRORS = {
    "AccessDenied": "AWS said Access Denied: the key may not put files in this bucket (check its IAM policy).",
    "InvalidAccessKeyId": "AWS doesn't know this AWS_ACCESS_KEY_ID (check it, or make a new access key).",
    "SignatureDoesNotMatch": "AWS_SECRET_ACCESS_KEY doesn't match the access key (check it, or make a new key).",
    "NoSuchBucket": "there is no bucket with the name in AWS_S3_BUCKET.",
    "PermanentRedirect": "the bucket is in another region than AWS_REGION.",
    "AuthorizationHeaderMalformed": "the bucket is in another region than AWS_REGION.",
    "BadDigest": "the copy arrived damaged, so S3 refused it. It will be tried again next time.",
    "XAmzContentChecksumMismatch": "the copy arrived damaged, so S3 refused it. It will be tried again next time.",
    "RequestTimeTooSkewed": "this PC's clock is wrong; set it to the right time and try again.",
}


def check_s3() -> int:
    """--check-s3: puts a small text file in the bucket."""
    try:
        target = s3_target()
        if target is None:
            print("AWS_S3_BUCKET isn't set in .env, so backups aren't copied to S3.")
            return 1
        key = put_in_s3(s3_client(target), target, "connection-check.txt",
                        f"PARCO backup connection check, {datetime.now():%Y-%m-%d %H:%M}.\n".encode(), "text/plain")
    except S3Problem as problem:
        print(f"S3 check failed: {problem}", file=sys.stderr)
        return 1
    print(f"S3 works: put s3://{target.bucket}/{key} (region {target.region}).")
    return 0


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
    label = backup_label(settings)
    target = BACKUP_DIR / f"{label}-{datetime.now():%Y-%m-%d_%H%M}.dump"
    partial = target.with_suffix(".partial")
    admin = admin_settings(settings)  # the account that owns every table, so nothing is left out
    # On Supabase, only our tables (the public schema): its own schemas (auth,
    # storage, ...) belong to Supabase and can't be restored anywhere else.
    only_ours = ["--schema=public"] if settings.supabase else []
    dumped = subprocess.run(
        [str(pg_dump), "--format=custom", f"--file={partial}", *only_ours, "--host", admin.db_host,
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
    for old in old_files(BACKUP_DIR, f"{label}-????-??-??_????.dump"):
        old.unlink()
    report = f"Saved {target.name} ({target.stat().st_size / 1024:,.0f} KB, {tables} tables), checked."

    # The locked copy off this PC: in the copy folder and/or in Amazon S3.
    folder = copy_dir()
    try:
        s3 = s3_target()
    except S3Problem as problem:
        return False, report + f" NOT copied to Amazon S3: {problem}"
    password = env_value("BACKUP_PASSWORD")
    if folder is None and s3 is None:
        return True, report + (" No copy off this PC: set BACKUP_COPY_DIR or AWS_S3_BUCKET in .env "
                               "(no OneDrive folder found).")
    if not password and interactive:
        password = ask_new_password() or ""
    if not password:
        return True, report + (" NOT copied off this PC: there is no backup password yet. Double-click "
                               "backup_db.bat once to choose one.")
    locked = await pgp(settings, target.read_bytes(), password, lock=True)
    if await pgp(settings, locked, password, lock=False) != target.read_bytes():
        return False, report + " The locked copy didn't unlock to the same file, so it wasn't saved."
    report += " Locked copy (checked: it unlocks)"
    if folder is not None:
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{target.name}.pgp").write_bytes(locked)
        for old in old_files(folder, f"{label}-????-??-??_????.dump.pgp"):
            old.unlink()
        report += f" in {folder}"
    if s3 is not None:
        try:
            key = put_in_s3(s3_client(s3), s3, f"{target.name}.pgp", locked, "application/pgp-encrypted")
        except S3Problem as problem:
            return False, report + f". NOT copied to Amazon S3: {problem}"
        report += f"{' and' if folder is not None else ''} in Amazon S3 (s3://{s3.bucket}/{key}, checked by S3)"
    return True, report + "."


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
    if args == ["--check-s3"]:
        return check_s3()
    if args not in ([], ["--ask"], ["--scheduled"]):
        print(__doc__)
        return 64

    if args != ["--scheduled"]:
        where = "Supabase" if settings.supabase else f"{settings.db_name} on {settings.db_host}:{settings.db_port}"
        print(f"Backing up {where} ...")
    try:
        ok, report = asyncio.run(back_up(settings, interactive=args == ["--ask"]))
    except Exception as error:  # noqa: BLE001 - the scheduled run has no window to show it in
        ok, report = False, f"Backup failed: {error}"
    log(("OK   " if ok else "FAIL ") + report)
    print(report, file=sys.stdout if ok else sys.stderr)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

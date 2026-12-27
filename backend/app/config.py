"""Settings, read from the .env file in the project folder.

A real environment variable with the same name wins over the file, so a
deployed server (or a second copy on another port) can be configured
without editing it. Secrets live only in .env, which is git-ignored.

The file is found next to this package, not in the current directory, so
`python -m app` works from any folder.

The database is PostgreSQL on this PC (DB_*), or the Supabase project in
the cloud when USE_SUPABASE=true (SUPABASE_DB_*; app/supabase.py moves the
data there and makes the server's own account, SUPABASE_APP_PASSWORD).
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field, replace
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

PROJECT_DIR = Path(__file__).resolve().parent.parent
ENV_FILE = PROJECT_DIR / ".env"

# The AI sales agent's model, unless AGENT_MODEL in .env names another.
DEFAULT_AGENT_MODEL = "claude-opus-5-5"


class ConfigError(Exception):
    """A missing or malformed setting, with a message that says how to fix it."""


@dataclass(frozen=True)
class Settings:
    db_host: str
    db_port: int
    db_name: str
    db_user: str
    db_password: str = field(repr=False)
    db_ssl: bool
    redis_url: str = field(repr=False)       # holds the Redis password; redis_where is safe to show
    server_host: str
    server_port: int
    cors_origin: str
    time_zone: str
    # The AI sales agent (python -m agent). Only the agent reads these; the
    # API server runs without them. repr=False keeps the key out of any
    # printed Settings.
    anthropic_api_key: str = field(default="", repr=False)
    agent_model: str = DEFAULT_AGENT_MODEL
    # The secret the n8n agent sends (X-Agent-Key) to the /agent routes.
    # Empty: those routes are off.
    agent_api_key: str = field(default="", repr=False)
    # Encrypts the owners' two-step login secrets in the database. Empty:
    # two-step login can't be turned on (start_server.bat adds one).
    two_step_key: str = field(default="", repr=False)
    # The administrator account (postgres) for migrations and backups, when
    # DB_USER is the server's own limited account (python -m
    # app.make_app_role). Empty: DB_USER does everything.
    db_admin_user: str = ""
    db_admin_password: str = field(default="", repr=False)
    # True when the database is the Supabase one (USE_SUPABASE=true in
    # .env, see supabase_settings), not PostgreSQL on this PC.
    supabase: bool = False
    # Connections the API server keeps open at most.
    db_pool_max: int = 10

    @property
    def redis_where(self) -> str:
        """Host and port of Redis, without the password, for messages."""
        parts = urlsplit(self.redis_url)
        tls = " (TLS)" if parts.scheme == "rediss" else ""
        return f"{parts.hostname}:{parts.port or 6379}{tls}"


def read_env_file(path: Path) -> dict[str, str]:
    """A minimal KEY=VALUE reader: blank lines and # comments are skipped and
    one pair of surrounding quotes is removed. The byte-order mark Windows
    Notepad can add is ignored (utf-8-sig), so the first key isn't misread.
    A missing file reads as empty."""
    if not path.exists():
        return {}
    values: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        key, sep, value = line.partition("=")
        key = key.strip()
        if not sep or not key:
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        values[key] = value
    return values


def redis_url_from(
    url: str, *, host: str, port: int, username: str, password: str, tls: bool
) -> str:
    """The Redis URL to connect with. REDIS_URL wins; otherwise one is built
    from REDIS_HOST/PORT/USERNAME/PASSWORD/TLS (a local Redis).

    Redis Cloud's Connect panel also offers a redis-cli command
    (`redis-cli -u redis://... [--tls]`), which is easy to paste instead of
    the bare URL, so the URL is taken out of whatever was pasted. The URL
    holds the password, so no error message here ever repeats it."""
    if url:
        found = re.search(r"rediss?://\S+", url)
        candidate = found.group(0) if found else url
        parts = urlsplit(candidate)
        if parts.scheme not in ("redis", "rediss") or not parts.hostname:
            raise ConfigError(
                "REDIS_URL must look like redis://default:PASSWORD@HOST:PORT (rediss:// for TLS)."
            )
        if re.search(r"(^|\s)--tls(\s|$)", url) and parts.scheme == "redis":
            candidate = "rediss" + candidate[len("redis"):]
        return candidate
    scheme = "rediss" if tls else "redis"
    auth = ""
    if password:
        auth = f"{quote(username, safe='')}:{quote(password, safe='')}@"
    return f"{scheme}://{auth}{host}:{port}"


# The server's own limited account in the Supabase database (python -m
# app.supabase makes it), like parco_app on this PC (app/make_app_role.py).
SUPABASE_APP_ROLE = "parco_app"
SUPABASE_POOL_MAX = 5


def supabase_login(role: str, admin_user: str) -> str:
    """The user name [role] signs in with. Supabase's pooler wants
    <role>.<project ref>, the ref being what follows "postgres." in the
    administrator's user name; a direct connection wants the role alone."""
    _, dot, ref = admin_user.partition(".")
    return f"{role}.{ref}" if dot and ref else role


def load_settings(path: Path = ENV_FILE, *, supabase: bool | None = None) -> Settings:
    """The settings from .env. With USE_SUPABASE=true the database is the
    Supabase one (SUPABASE_DB_* below) instead of DB_*; [supabase] says
    which to use regardless (python -m app.supabase needs both)."""
    values = {**read_env_file(path), **os.environ}

    def optional(key: str, fallback: str) -> str:
        value = (values.get(key) or "").strip()
        return value or fallback

    def required(key: str) -> str:
        value = (values.get(key) or "").strip()
        if not value:
            raise ConfigError(
                f"{key} is not set. Copy .env.example to .env in {PROJECT_DIR} and fill it in."
            )
        return value

    def port(key: str, fallback: int) -> int:
        raw = optional(key, str(fallback))
        if not raw.isdecimal() or not 1 <= int(raw) <= 65535:
            raise ConfigError(f'{key} must be a port number from 1 to 65535, but it is "{raw}".')
        return int(raw)

    use_supabase = optional("USE_SUPABASE", "false").lower() == "true" if supabase is None else supabase
    if use_supabase:
        # The Supabase project's Connect panel, "Session pooler": host, port,
        # database and user (postgres.<project ref>), and the database
        # password chosen when the project was made. The server signs in
        # as its own limited account once python -m app.supabase --move has
        # made it (SUPABASE_APP_PASSWORD); until then, as the administrator.
        def needed(key: str) -> str:
            value = (values.get(key) or "").strip()
            if not value:
                raise ConfigError(f"{key} is not set. Fill in the Supabase settings in .env "
                                  f"(README.md, \"Moving the database to Supabase\").")
            return value

        admin_user, admin_password = needed("SUPABASE_DB_USER"), values.get("SUPABASE_DB_PASSWORD", "")
        if not admin_password:
            raise ConfigError("SUPABASE_DB_PASSWORD is not set: the database password of your Supabase project.")
        app_password = values.get("SUPABASE_APP_PASSWORD", "")
        database = dict(
            db_host=needed("SUPABASE_DB_HOST"),
            db_port=port("SUPABASE_DB_PORT", 5432),
            db_name=optional("SUPABASE_DB_NAME", "postgres"),
            db_user=supabase_login(SUPABASE_APP_ROLE, admin_user) if app_password else admin_user,
            db_password=app_password or admin_password,
            db_ssl=True,
            db_admin_user=admin_user if app_password else "",
            db_admin_password=admin_password if app_password else "",
            supabase=True,
            db_pool_max=SUPABASE_POOL_MAX,
        )
    else:
        database = dict(
            db_host=optional("DB_HOST", "localhost"),
            db_port=port("DB_PORT", 5432),
            db_name=required("DB_NAME"),
            db_user=required("DB_USER"),
            # Not stripped: a password may legitimately start or end with a space.
            db_password=values.get("DB_PASSWORD", ""),
            db_ssl=optional("DB_SSL", "false").lower() == "true",
            db_admin_user=optional("DB_ADMIN_USER", ""),
            db_admin_password=values.get("DB_ADMIN_PASSWORD", ""),
        )

    return Settings(
        **database,
        redis_url=redis_url_from(
            optional("REDIS_URL", ""),
            host=optional("REDIS_HOST", "localhost"),
            port=port("REDIS_PORT", 6379),
            username=optional("REDIS_USERNAME", ""),
            password=unquote(values.get("REDIS_PASSWORD", "")),
            tls=optional("REDIS_TLS", "false").lower() == "true",
        ),
        # 0.0.0.0: reachable from a phone on the same Wi-Fi, like the Dart
        # server. 127.0.0.1 keeps it to this PC.
        server_host=optional("SERVER_HOST", "0.0.0.0"),
        server_port=port("SERVER_PORT", 8080),
        cors_origin=optional("CORS_ORIGIN", "*"),
        time_zone=optional("TIME_ZONE", "Asia/Karachi"),
        anthropic_api_key=optional("ANTHROPIC_API_KEY", ""),
        agent_model=optional("AGENT_MODEL", DEFAULT_AGENT_MODEL),
        agent_api_key=optional("AGENT_API_KEY", ""),
        two_step_key=optional("TWO_STEP_KEY", ""),
    )


def admin_settings(settings: Settings) -> Settings:
    """The same settings, signed in as the administrator account when one is
    set (DB_ADMIN_USER): for migrations, backups and making the server's own
    account. Without one, DB_USER is the administrator."""
    if not settings.db_admin_user:
        return settings
    return replace(settings, db_user=settings.db_admin_user, db_password=settings.db_admin_password)

"""Settings, read from the .env file in the project folder.

A real environment variable with the same name wins over the file, so a
deployed server (or a second copy on another port) can be configured
without editing it. Secrets live only in .env, which is git-ignored.

The file is found next to this package, not in the current directory, so
`python -m app` works from any folder.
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
    db_password: str
    db_ssl: bool
    redis_url: str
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


def load_settings(path: Path = ENV_FILE) -> Settings:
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

    return Settings(
        db_host=optional("DB_HOST", "localhost"),
        db_port=port("DB_PORT", 5432),
        db_name=required("DB_NAME"),
        db_user=required("DB_USER"),
        # Not stripped: a password may legitimately start or end with a space.
        db_password=values.get("DB_PASSWORD", ""),
        db_ssl=optional("DB_SSL", "false").lower() == "true",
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
        db_admin_user=optional("DB_ADMIN_USER", ""),
        db_admin_password=values.get("DB_ADMIN_PASSWORD", ""),
    )


def admin_settings(settings: Settings) -> Settings:
    """The same settings, signed in as the administrator account when one is
    set (DB_ADMIN_USER): for migrations, backups and making the server's own
    account. Without one, DB_USER is the administrator."""
    if not settings.db_admin_user:
        return settings
    return replace(settings, db_user=settings.db_admin_user, db_password=settings.db_admin_password)

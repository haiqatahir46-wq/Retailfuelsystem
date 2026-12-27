"""python -m app.ensure_keys: adds the server's own secret keys to .env when
they're missing. start_server.bat runs it before starting the server.

- TWO_STEP_KEY encrypts the owners' two-step login secrets in the database.
  Keep it: without it, owners who use two-step login can't sign in until
  `python -m app.two_step_reset <email>` turns it off for them.

A key is a random 64-character hex string, written into .env once and never
printed.
"""
from __future__ import annotations

import re
import secrets
import sys

from .config import ENV_FILE, read_env_file


def set_env_value(name: str, value: str, comment: str) -> None:
    """Writes [name]=[value] into .env: replaces the line that sets it (empty
    or not), or adds the line with a comment above it. Never prints it."""
    text = ENV_FILE.read_text(encoding="utf-8-sig") if ENV_FILE.exists() else ""
    line = re.compile(rf"^{re.escape(name)}=.*$", flags=re.MULTILINE)
    if line.search(text):
        text = line.sub(lambda _: f"{name}={value}", text, count=1)
    else:
        if text and not text.endswith("\n"):
            text += "\n"
        text += f"\n# {comment}\n{name}={value}\n"
    ENV_FILE.write_text(text, encoding="utf-8")


def ensure_env_key(name: str, comment: str) -> bool:
    """Writes [name]=<new random key> into .env if it has no value there.
    True when a key was added."""
    if (read_env_file(ENV_FILE).get(name) or "").strip():
        return False
    set_env_value(name, secrets.token_hex(32), comment)
    return True


def main() -> int:
    if not ENV_FILE.exists():
        print(".env is missing. Copy .env.example to .env and fill it in first.")
        return 1
    if ensure_env_key("TWO_STEP_KEY", "Encrypts the owners' two-step login secrets (written by app/ensure_keys.py). "
                                      "Keep it: losing it switches two-step login off for everyone."):
        print("Added TWO_STEP_KEY to .env (it encrypts two-step login secrets; keep it safe).")
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Reading and checking request bodies.

Every refusal is an ApiError whose message is safe to show the user; the
app shows it as it is. The messages match the original Dart backend word
for word, so the app and the Postman tests can't tell the two apart.
"""
from __future__ import annotations

import json
import math
import re
from decimal import Decimal
from typing import Any

from .calculations import format_thousands

# PostgreSQL integer ids stop here; anything bigger can't exist.
MAX_ID = 2_147_483_647

_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class ApiError(Exception):
    """A request the API refuses: becomes {"error": message} with [status]."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def is_valid_email(text: str) -> bool:
    return bool(_EMAIL.match(text))


def parse_json(raw: bytes) -> dict[str, Any]:
    """The request body as a JSON object; an empty body reads as {}."""
    if not raw.strip():
        return {}
    try:
        data = json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        raise ApiError(400, "The request body is not valid JSON.") from None
    if not isinstance(data, dict):
        raise ApiError(400, "The request body must be a JSON object.")
    return data


def require_string(body: dict[str, Any], key: str, *, max_length: int = 200, trim: bool = True) -> str:
    value = body.get(key)
    if not isinstance(value, str):
        raise ApiError(422, f'"{key}" is required.')
    text = value.strip() if trim else value
    if not text:
        raise ApiError(422, f'"{key}" is required.')
    if len(text) > max_length:
        raise ApiError(422, f'"{key}" is too long (max {max_length} characters).')
    return text


def optional_string(body: dict[str, Any], key: str, *, max_length: int = 200) -> str | None:
    """Trimmed text, or None when [key] is absent. An empty string stays
    empty, so a client can clear an optional field."""
    value = body.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise ApiError(422, f'"{key}" must be text.')
    text = value.strip()
    if len(text) > max_length:
        raise ApiError(422, f'"{key}" is too long (max {max_length} characters).')
    return text


def _is_number(value: Any) -> bool:
    # bool is an int in Python, but true isn't a number of litres. An int is
    # always finite (and math.isfinite would overflow on a 400-digit one);
    # Python's JSON reader turns NaN, Infinity and 1e400 into non-finite
    # floats, which are refused.
    if isinstance(value, bool):
        return False
    return isinstance(value, int) or (isinstance(value, float) and math.isfinite(value))


def require_number(body: dict[str, Any], key: str, *, minimum: Decimal, maximum: Decimal) -> Decimal:
    """A finite number from [minimum] to [maximum], as an exact Decimal
    (via its JSON text, so 0.1 stays 0.1)."""
    value = body.get(key)
    if not _is_number(value):
        raise ApiError(422, f'"{key}" must be a number.')
    number = Decimal(str(value))
    if number < minimum:
        raise ApiError(422, f'"{key}" must be at least {format_thousands(minimum)}.')
    if number > maximum:
        raise ApiError(422, f'"{key}" must be at most {format_thousands(maximum)}.')
    return number


def require_int(body: dict[str, Any], key: str, *, minimum: int, maximum: int) -> int:
    """A whole number from [minimum] to [maximum]; JSON 3.0 counts as 3."""
    value = body.get(key)
    if not _is_number(value) or value != int(value):
        raise ApiError(422, f'"{key}" must be a whole number.')
    number = int(value)
    if not minimum <= number <= maximum:
        raise ApiError(422, f'"{key}" must be from {minimum} to {maximum}.')
    return number


def parse_id(raw: Any) -> int:
    """A record id from the URL or the body: sent as a string (the app keeps
    ids as strings) or a bare number. Anything else - including a number
    too big for a database id - is "not found", since no such record can
    exist."""
    if isinstance(raw, bool):
        raise ApiError(404, "Not found.")
    if isinstance(raw, int):
        number = raw
    elif isinstance(raw, str) and raw.strip().isascii() and raw.strip().isdecimal():
        # isascii: str.isdecimal() alone also accepts digits like "١٢".
        number = int(raw.strip())
    else:
        raise ApiError(404, "Not found.")
    if not 0 < number <= MAX_ID:
        raise ApiError(404, "Not found.")
    return number

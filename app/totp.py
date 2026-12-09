"""Two-step login codes: time-based one-time passwords (TOTP, RFC 6238).

The same codes Google Authenticator, Microsoft Authenticator and other
authenticator apps show: 6 digits from HMAC-SHA1 of a shared secret and the
current 30-second step. Only the standard library is used.

The owner's phone and the server share the secret once (as a QR code of
provisioning_uri); after that, a code proves the person signing in holds
that phone.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import struct
from urllib.parse import quote

STEP_SECONDS = 30
DIGITS = 6
# Codes from the step before and after are accepted too, for a phone clock
# up to 30 seconds off.
DRIFT_STEPS = 1
ISSUER = "PARCO Fuel System"


def new_secret() -> str:
    """A new shared secret: 20 random bytes (160 bits, as RFC 4226 advises), in base32."""
    return base64.b32encode(secrets.token_bytes(20)).decode("ascii")


def _key(secret: str) -> bytes:
    cleaned = secret.replace(" ", "").upper()
    return base64.b32decode(cleaned + "=" * (-len(cleaned) % 8))


def code_at(secret: str, step: int) -> str:
    """The 6-digit code for one 30-second step (RFC 4226's HOTP of the step)."""
    digest = hmac.new(_key(secret), struct.pack(">Q", step), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    number = struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return str(number % 10 ** DIGITS).zfill(DIGITS)


def step_of(unix_time: float) -> int:
    return int(unix_time // STEP_SECONDS)


def matching_step(secret: str, code: str, unix_time: float) -> int | None:
    """The step [code] belongs to (now, or one step either side), or None
    when it matches none. Compared in constant time."""
    code = (code or "").replace(" ", "")
    if len(code) != DIGITS or not (code.isascii() and code.isdigit()):  # plain 0-9 only
        return None
    now = step_of(unix_time)
    found = None
    for step in range(now - DRIFT_STEPS, now + DRIFT_STEPS + 1):
        if hmac.compare_digest(code_at(secret, step), code):
            found = step
    return found


def provisioning_uri(secret: str, account: str) -> str:
    """The otpauth:// link an authenticator app reads from the QR code."""
    label = quote(f"{ISSUER}:{account}")
    return (f"otpauth://totp/{label}?secret={secret}&issuer={quote(ISSUER)}"
            f"&algorithm=SHA1&digits={DIGITS}&period={STEP_SECONDS}")

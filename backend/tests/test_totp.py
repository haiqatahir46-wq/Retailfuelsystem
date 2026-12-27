"""Two-step login codes (app/totp.py) against the RFC 6238 reference values."""
from __future__ import annotations

import base64

from app import totp

# RFC 6238 Appendix B, SHA-1: the secret is the ASCII "12345678901234567890";
# the RFC prints 8 digits, an authenticator app shows the last 6.
RFC_SECRET = base64.b32encode(b"12345678901234567890").decode()
RFC_VECTORS = [(59, "94287082"), (1111111109, "07081804"), (1111111111, "14050471"),
               (1234567890, "89005924"), (2000000000, "69279037"), (20000000000, "65353130")]


def test_codes_match_the_rfc_6238_reference_values():
    for unix_time, eight_digits in RFC_VECTORS:
        assert totp.code_at(RFC_SECRET, totp.step_of(unix_time)) == eight_digits[-6:], unix_time


def test_a_code_is_accepted_for_its_step_and_one_either_side():
    now = 1_795_700_000
    step = totp.step_of(now)
    for offset in (-1, 0, 1):
        code = totp.code_at(RFC_SECRET, step + offset)
        assert totp.matching_step(RFC_SECRET, code, now) == step + offset
    for offset in (-3, -2, 2, 3):
        assert totp.matching_step(RFC_SECRET, totp.code_at(RFC_SECRET, step + offset), now) is None


def test_bad_codes_are_refused():
    now = 1_795_700_000
    good = totp.code_at(RFC_SECRET, totp.step_of(now))
    assert totp.matching_step(RFC_SECRET, f"{good[:3]} {good[3:]}", now) is not None  # a space is fine
    for bad in ("", "12345", "1234567", "abcdef", None, "１２３４５６"):
        assert totp.matching_step(RFC_SECRET, bad, now) is None, bad


def test_new_secrets_are_160_bit_and_differ():
    first, second = totp.new_secret(), totp.new_secret()
    assert first != second and len(first) == 32 and len(base64.b32decode(first)) == 20


def test_the_qr_code_link():
    uri = totp.provisioning_uri("JBSWY3DPEHPK3PXP", "owner@parco.example")
    assert uri == ("otpauth://totp/PARCO%20Fuel%20System%3Aowner%40parco.example?secret=JBSWY3DPEHPK3PXP"
                   "&issuer=PARCO%20Fuel%20System&algorithm=SHA1&digits=6&period=30")

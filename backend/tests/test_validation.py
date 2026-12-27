"""Request-body checks and their messages (the same words as the Dart backend)."""
from decimal import Decimal as D

import pytest

from app.validation import (
    ApiError,
    is_valid_email,
    optional_string,
    parse_id,
    parse_json,
    require_int,
    require_number,
    require_string,
)


def _refused(call, *args, **kwargs) -> tuple[int, str]:
    with pytest.raises(ApiError) as caught:
        call(*args, **kwargs)
    return caught.value.status, caught.value.message


def test_parse_json():
    assert parse_json(b"") == {}
    assert parse_json(b"   ") == {}
    assert parse_json(b'{"a": 1}') == {"a": 1}
    assert _refused(parse_json, b"{bad") == (400, "The request body is not valid JSON.")
    assert _refused(parse_json, b"\xff\xfe\x00") == (400, "The request body is not valid JSON.")
    assert _refused(parse_json, b"[1, 2]") == (400, "The request body must be a JSON object.")


def test_require_string():
    assert require_string({"name": "  Ali  "}, "name") == "Ali"
    assert require_string({"pw": " pw "}, "pw", trim=False) == " pw "
    assert _refused(require_string, {}, "name") == (422, '"name" is required.')
    assert _refused(require_string, {"name": "   "}, "name") == (422, '"name" is required.')
    assert _refused(require_string, {"name": 5}, "name") == (422, '"name" is required.')
    assert _refused(require_string, {"name": "x" * 101}, "name", max_length=100) == (
        422, '"name" is too long (max 100 characters).',
    )


def test_optional_string():
    assert optional_string({}, "location") is None
    assert optional_string({"location": None}, "location") is None
    assert optional_string({"location": "  "}, "location") == ""  # clears the field
    assert _refused(optional_string, {"location": 5}, "location") == (422, '"location" must be text.')


def test_require_number():
    assert require_number({"litres": 0.1}, "litres", minimum=D(0), maximum=D(10)) == D("0.1")  # exact
    assert require_number({"litres": 5}, "litres", minimum=D(1), maximum=D(10)) == D(5)
    for bad in (True, "5", None, float("nan"), float("inf"), [1]):
        assert _refused(require_number, {"litres": bad}, "litres", minimum=D(0), maximum=D(10)) == (
            422, '"litres" must be a number.',
        )
    assert _refused(require_number, {"litres": 0}, "litres", minimum=D(1), maximum=D(10)) == (
        422, '"litres" must be at least 1.',
    )
    assert _refused(require_number, {"litres": 10**400}, "litres", minimum=D(1), maximum=D(1_000_000)) == (
        422, '"litres" must be at most 1,000,000.',
    )


def test_require_int():
    assert require_int({"n": 3}, "n", minimum=1, maximum=20) == 3
    assert require_int({"n": 3.0}, "n", minimum=1, maximum=20) == 3
    for bad in (3.5, True, "3", None):
        assert _refused(require_int, {"n": bad}, "n", minimum=1, maximum=20) == (422, '"n" must be a whole number.')
    assert _refused(require_int, {"n": 0}, "n", minimum=1, maximum=20) == (422, '"n" must be from 1 to 20.')
    assert _refused(require_int, {"n": 21}, "n", minimum=1, maximum=20) == (422, '"n" must be from 1 to 20.')


def test_parse_id():
    assert parse_id("34") == 34
    assert parse_id(" 34 ") == 34
    assert parse_id(34) == 34
    assert parse_id("2147483647") == 2147483647
    for bad in ("0", "-1", "abc", "", None, True, 0, "3.5", "2147483648", "١٢", 10**20):
        assert _refused(parse_id, bad) == (404, "Not found.")


@pytest.mark.parametrize(
    ("email", "valid"),
    [
        ("owner@parco.example", True),
        ("a@b.co", True),
        ("not-an-email", False),
        ("a@b", False),
        ("a b@c.com", False),
        ("@c.com", False),
    ],
)
def test_is_valid_email(email, valid):
    assert is_valid_email(email) is valid

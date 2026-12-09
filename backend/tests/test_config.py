"""Reading .env and building the Redis URL."""
import pytest

from app.config import ConfigError, load_settings, read_env_file, redis_url_from

KEYS = (
    "DB_HOST DB_PORT DB_NAME DB_USER DB_PASSWORD DB_SSL REDIS_URL REDIS_HOST REDIS_PORT "
    "REDIS_USERNAME REDIS_PASSWORD REDIS_TLS SERVER_HOST SERVER_PORT CORS_ORIGIN TIME_ZONE"
).split()


@pytest.fixture
def env_file(tmp_path, monkeypatch):
    """A temporary .env, with no real environment variables in the way."""
    for key in KEYS:
        monkeypatch.delenv(key, raising=False)
    path = tmp_path / ".env"

    def write(text: str):
        path.write_text(text, encoding="utf-8")
        return path

    return write


def test_read_env_file(tmp_path):
    path = tmp_path / ".env"
    # Notepad's byte-order mark, comments, blanks, quotes and junk lines.
    path.write_text("﻿DB_NAME=fuel\n# a comment\n\nDB_PASSWORD=' p w '\nBROKEN\n=nokey\nX=\"quoted\"\n",
                    encoding="utf-8")
    assert read_env_file(path) == {"DB_NAME": "fuel", "DB_PASSWORD": " p w ", "X": "quoted"}
    assert read_env_file(tmp_path / "missing.env") == {}


def test_redis_url_from_a_url_or_a_pasted_command():
    kw = dict(host="localhost", port=6379, username="", password="", tls=False)
    assert redis_url_from("redis://default:pw@host:123", **kw) == "redis://default:pw@host:123"
    assert redis_url_from("redis-cli -u redis://default:pw@host:123", **kw) == "redis://default:pw@host:123"
    assert redis_url_from("redis-cli -u redis://default:pw@host:123 --tls", **kw) == "rediss://default:pw@host:123"
    assert redis_url_from("rediss://default:pw@host:123 --tls", **kw) == "rediss://default:pw@host:123"


def test_a_bad_redis_url_is_refused_without_repeating_the_password():
    with pytest.raises(ConfigError) as caught:
        redis_url_from("http://default:secretpw@host:1", host="", port=6379, username="", password="", tls=False)
    assert "secretpw" not in str(caught.value)


def test_redis_url_built_from_parts():
    assert redis_url_from("", host="localhost", port=6379, username="", password="", tls=False) == \
        "redis://localhost:6379"
    assert redis_url_from("", host="h", port=1, username="default", password="p@ss:word", tls=True) == \
        "rediss://default:p%40ss%3Aword@h:1"


def test_defaults(env_file):
    s = load_settings(env_file("DB_NAME=fuel\nDB_USER=postgres\n"))
    assert (s.db_host, s.db_port, s.db_name, s.db_user, s.db_password, s.db_ssl) == (
        "localhost", 5432, "fuel", "postgres", "", False,
    )
    assert (s.server_host, s.server_port, s.cors_origin, s.time_zone) == ("0.0.0.0", 8080, "*", "Asia/Karachi")
    assert s.redis_url == "redis://localhost:6379"
    assert s.redis_where == "localhost:6379"


def test_missing_and_malformed_settings(env_file):
    with pytest.raises(ConfigError, match="DB_NAME"):
        load_settings(env_file("DB_USER=postgres\n"))
    for port in ("abc", "0", "70000", "-1"):
        with pytest.raises(ConfigError, match="SERVER_PORT"):
            load_settings(env_file(f"DB_NAME=f\nDB_USER=u\nSERVER_PORT={port}\n"))


def test_environment_wins_over_the_file(env_file, monkeypatch):
    path = env_file("DB_NAME=fuel\nDB_USER=postgres\nSERVER_PORT=8080\n")
    monkeypatch.setenv("SERVER_PORT", "8081")
    assert load_settings(path).server_port == 8081


def test_password_keeps_its_spaces(env_file):
    s = load_settings(env_file("DB_NAME=f\nDB_USER=u\nDB_PASSWORD=' secret '\n"))
    assert s.db_password == " secret "

"""The parts of the move to Supabase (app/supabase.py) that need no database.
The whole move was rehearsed against a stand-in Supabase (see
CLOUD_ML_AUDIT.md); it never runs in the unit tests."""
import base64
import hashlib
import hmac
import re
import subprocess

from app import supabase as sb


def test_the_password_is_sent_as_a_scram_verifier_never_as_itself():
    salt = b"0123456789abcdef"
    verifier = sb.scram_verifier("s3cret-pw", salt=salt)
    assert "s3cret-pw" not in verifier
    found = re.fullmatch(r"SCRAM-SHA-256\$4096:([A-Za-z0-9+/=]+)\$([A-Za-z0-9+/=]+):([A-Za-z0-9+/=]+)", verifier)
    assert found and base64.b64decode(found.group(1)) == salt
    # RFC 5802: StoredKey = SHA-256(HMAC(SaltedPassword, "Client Key")), ServerKey = HMAC(SaltedPassword, "Server Key")
    salted = hashlib.pbkdf2_hmac("sha256", b"s3cret-pw", salt, 4096)
    assert base64.b64decode(found.group(2)) == hashlib.sha256(
        hmac.new(salted, b"Client Key", hashlib.sha256).digest()).digest()
    assert base64.b64decode(found.group(3)) == hmac.new(salted, b"Server Key", hashlib.sha256).digest()
    assert sb.scram_verifier("s3cret-pw") != sb.scram_verifier("s3cret-pw")   # a fresh salt each time


def test_the_restore_list_leaves_out_extensions_and_the_public_schema():
    listing = "\n".join([
        ";",
        "; Archive created at 2026-12-27 10:00:00 PKT",
        "3; 3079 16385 EXTENSION - pgcrypto ",
        "4213; 0 0 COMMENT - EXTENSION pgcrypto ",
        "5; 2615 2200 SCHEMA - public pg_database_owner",
        "4214; 0 0 COMMENT - SCHEMA public pg_database_owner",
        "215; 1259 16386 TABLE public stations postgres",
        "230; 1255 16500 FUNCTION public station_of_nozzle(integer) postgres",
        "4100; 0 16386 TABLE DATA public stations postgres",
    ])
    kept = sb.restore_list(listing).splitlines()
    assert kept == [";", "; Archive created at 2026-12-27 10:00:00 PKT",
                    "215; 1259 16386 TABLE public stations postgres",
                    "230; 1255 16500 FUNCTION public station_of_nozzle(integer) postgres",
                    "4100; 0 16386 TABLE DATA public stations postgres"]


def test_the_locks_take_the_web_api_roles_out_and_let_only_parco_app_in():
    sql = sb.lock_down_statements(["sales", "users"], app_role="parco_app", api_roles=["anon", "authenticated"])
    assert "REVOKE ALL ON ALL TABLES IN SCHEMA public FROM anon, authenticated" in sql
    assert "ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON TABLES FROM anon, authenticated" in sql
    assert "REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA public FROM PUBLIC" in sql
    assert "GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA public TO parco_app" in sql
    for table in ("sales", "users"):
        assert f'ALTER TABLE public."{table}" ENABLE ROW LEVEL SECURITY' in sql
        assert (f'CREATE POLICY parco_app_all ON public."{table}" FOR ALL TO parco_app '
                "USING (true) WITH CHECK (true)") in sql
    # No API roles (not Supabase) and no parco_app yet: row level security, nothing else.
    bare = sb.lock_down_statements(["sales"], app_role=None, api_roles=[])
    assert bare == ["REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA public FROM PUBLIC",
                    'ALTER TABLE public."sales" ENABLE ROW LEVEL SECURITY']


def test_parco_app_may_change_rows_but_not_tables():
    sql = sb.app_role_statements('"postgres"', extension_schema="extensions")
    assert "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO parco_app" in sql
    assert "REVOKE INSERT, UPDATE, DELETE ON public.schema_migrations FROM parco_app" in sql
    assert 'GRANT USAGE ON SCHEMA "extensions" TO parco_app' in sql
    assert not any("CREATE ON SCHEMA" in s or "ALL PRIVILEGES" in s for s in sql)
    for elsewhere in ("public", None):          # pgcrypto in public (this PC) or not there
        assert not any("extensions" in s for s in sb.app_role_statements('"p"', extension_schema=elsewhere))


def test_parco_app_finds_pgcrypto_directly_or_through_parco_crypto():
    assert sb.search_path_statement("extensions", direct=True) == \
        'ALTER ROLE parco_app SET search_path = "$user", public, "extensions"'
    assert sb.search_path_statement("extensions", direct=False) == \
        'ALTER ROLE parco_app SET search_path = "$user", public, parco_crypto'
    assert sb.search_path_statement("public", direct=True) == 'ALTER ROLE parco_app SET search_path = "$user", public'


def test_the_parco_crypto_functions_run_only_pgcryptos_own_and_only_for_parco_app():
    sql = sb.crypto_function_statements("extensions")
    assert sql[:3] == ["CREATE SCHEMA IF NOT EXISTS parco_crypto", "REVOKE ALL ON SCHEMA parco_crypto FROM PUBLIC",
                       "GRANT USAGE ON SCHEMA parco_crypto TO parco_app"]
    made = [s for s in sql if s.startswith("CREATE OR REPLACE FUNCTION")]
    assert len(made) == len(sb.CRYPTO_FUNCTIONS) == 6
    assert ("CREATE OR REPLACE FUNCTION parco_crypto.pgp_sym_encrypt_bytea(bytea, text, text) RETURNS bytea "
            "LANGUAGE sql VOLATILE STRICT SECURITY DEFINER SET search_path = '' "
            'AS $fn$ SELECT "extensions".pgp_sym_encrypt_bytea($1, $2, $3) $fn$') in made
    assert ("CREATE OR REPLACE FUNCTION parco_crypto.crypt(text, text) RETURNS text LANGUAGE sql IMMUTABLE STRICT "
            "SECURITY DEFINER SET search_path = '' AS $fn$ SELECT \"extensions\".crypt($1, $2) $fn$") in made
    for statement in made:
        assert "SECURITY DEFINER SET search_path = ''" in statement
    for name, args, _, _ in sb.CRYPTO_FUNCTIONS:
        assert f"REVOKE ALL ON FUNCTION parco_crypto.{name}({args}) FROM PUBLIC" in sql
        assert f"GRANT EXECUTE ON FUNCTION parco_crypto.{name}({args}) TO parco_app" in sql


def test_the_pg_dump_version_is_read_from_its_banner(monkeypatch, tmp_path):
    def fake_run(args, **kwargs):
        return subprocess.CompletedProcess(args, 0, stdout="pg_dump (PostgreSQL) 18.6\n", stderr="")

    monkeypatch.setattr(sb.subprocess, "run", fake_run)
    assert sb.pg_major(tmp_path / "pg_dump.exe") == 18

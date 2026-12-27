"""Backup copies to Amazon S3 (app/backup.py).

No AWS account is needed: botocore's Stubber answers in place of S3 and
checks each request against S3's own API description, and pg_dump and
pgcrypto are stand-ins, so these never touch the network or the database.
"""
from __future__ import annotations

import asyncio
import subprocess
from pathlib import Path
from types import SimpleNamespace

import boto3
import pytest
from botocore.exceptions import EndpointConnectionError, NoCredentialsError
from botocore.stub import ANY, Stubber

from app import backup

TARGET = backup.S3Target(bucket="parco-test-bucket", region="ap-south-1", prefix="parco-backups/",
                         key_id="AKIAEXAMPLEKEY", secret="example-secret")


def s3():
    return boto3.client("s3", region_name="ap-south-1", aws_access_key_id="AKIAEXAMPLEKEY",
                        aws_secret_access_key="example-secret")


def settings_from(monkeypatch, values: dict[str, str]):
    monkeypatch.setattr(backup, "env_value", lambda name: values.get(name, ""))


# ---- The upload ---------------------------------------------------------------------------------

def test_a_copy_goes_up_with_its_checksum_and_is_kept_encrypted():
    client = s3()
    data = b"\x8c\x0d locked backup bytes"
    with Stubber(client) as stub:
        stub.add_response("put_object", {"ETag": '"etag"'}, {
            "Bucket": "parco-test-bucket", "Key": "parco-backups/db-2026-12-21_2100.dump.pgp", "Body": data,
            "ChecksumAlgorithm": "CRC32", "ServerSideEncryption": "AES256", "ContentType": "application/pgp-encrypted"})
        key = backup.put_in_s3(client, TARGET, "db-2026-12-21_2100.dump.pgp", data, "application/pgp-encrypted")
        stub.assert_no_pending_responses()
    assert key == "parco-backups/db-2026-12-21_2100.dump.pgp"


@pytest.mark.parametrize(("code", "status", "message"), [
    ("AccessDenied", 403, "AWS said Access Denied: the key may not put files in this bucket (check its IAM policy)."),
    ("InvalidAccessKeyId", 403, "AWS doesn't know this AWS_ACCESS_KEY_ID (check it, or make a new access key)."),
    ("SignatureDoesNotMatch", 403, "AWS_SECRET_ACCESS_KEY doesn't match the access key (check it, or make a new key)."),
    ("NoSuchBucket", 404, "there is no bucket with the name in AWS_S3_BUCKET."),
    ("PermanentRedirect", 301, "the bucket is in another region than AWS_REGION."),
    ("BadDigest", 400, "the copy arrived damaged, so S3 refused it. It will be tried again next time."),
    ("RequestTimeTooSkewed", 403, "this PC's clock is wrong; set it to the right time and try again."),
    ("SlowDown", 503, "S3 refused it (SlowDown)."),
])
def test_what_s3_refuses_reads_plainly(code, status, message):
    client = s3()
    with Stubber(client) as stub:
        stub.add_client_error("put_object", service_error_code=code, service_message="raw AWS text",
                              http_status_code=status)
        with pytest.raises(backup.S3Problem) as problem:
            backup.put_in_s3(client, TARGET, "x.pgp", b"x", "application/pgp-encrypted")
    assert str(problem.value) == message
    assert "raw AWS text" not in str(problem.value)


class Raises:
    def __init__(self, error):
        self.error = error

    def put_object(self, **_):
        raise self.error


def test_no_key_and_no_internet():
    with pytest.raises(backup.S3Problem, match="there is no AWS key: set AWS_ACCESS_KEY_ID and AWS_SECRET_ACCESS_KEY"):
        backup.put_in_s3(Raises(NoCredentialsError()), TARGET, "x.pgp", b"x", "text/plain")
    offline = EndpointConnectionError(endpoint_url="https://parco-test-bucket.s3.ap-south-1.amazonaws.com")
    with pytest.raises(backup.S3Problem) as problem:
        backup.put_in_s3(Raises(offline), TARGET, "x.pgp", b"x", "text/plain")
    assert str(problem.value) == ("S3 couldn't be reached (EndpointConnectionError). Check the internet connection "
                                  "and AWS_REGION.")


# ---- The settings ----------------------------------------------------------------------------------

def test_the_bucket_from_env(monkeypatch):
    settings_from(monkeypatch, {})
    assert backup.s3_target() is None  # no bucket: no S3 copy
    settings_from(monkeypatch, {"AWS_S3_BUCKET": "my-bucket"})
    with pytest.raises(backup.S3Problem, match="AWS_REGION isn't set"):
        backup.s3_target()
    settings_from(monkeypatch, {"AWS_S3_BUCKET": "my-bucket", "AWS_REGION": "ap-south-1",
                                "AWS_ACCESS_KEY_ID": "AKIAEXAMPLEKEY", "AWS_SECRET_ACCESS_KEY": "example-secret"})
    target = backup.s3_target()
    assert (target.bucket, target.region, target.prefix) == ("my-bucket", "ap-south-1", "parco-backups/")
    assert "example-secret" not in repr(target) and "AKIAEXAMPLEKEY" not in repr(target)
    settings_from(monkeypatch, {"AWS_S3_BUCKET": "my-bucket", "AWS_REGION": "ap-south-1",
                                "AWS_S3_PREFIX": "/station/backups/"})
    assert backup.s3_target().key_for("a.pgp") == "station/backups/a.pgp"


def test_check_s3(monkeypatch, capsys):
    settings_from(monkeypatch, {})
    assert backup.check_s3() == 1
    assert "AWS_S3_BUCKET isn't set" in capsys.readouterr().out
    settings_from(monkeypatch, {"AWS_S3_BUCKET": "parco-test-bucket", "AWS_REGION": "ap-south-1"})
    client = s3()
    monkeypatch.setattr(backup, "s3_client", lambda target: client)
    with Stubber(client) as stub:
        stub.add_response("put_object", {}, {"Bucket": "parco-test-bucket", "Key": "parco-backups/connection-check.txt",
                                             "Body": ANY, "ChecksumAlgorithm": "CRC32", "ServerSideEncryption": "AES256",
                                             "ContentType": "text/plain"})
        stub.add_client_error("put_object", service_error_code="AccessDenied", http_status_code=403)
        assert backup.check_s3() == 0
        assert capsys.readouterr().out.strip() == (
            "S3 works: put s3://parco-test-bucket/parco-backups/connection-check.txt (region ap-south-1).")
        assert backup.check_s3() == 1
        assert "S3 check failed: AWS said Access Denied" in capsys.readouterr().err


# ---- A whole backup, with S3 ------------------------------------------------------------------------

DUMP = b"PGDMP the database, unlocked"


@pytest.fixture
def backed_up(monkeypatch, tmp_path):
    """back_up() with stand-ins for pg_dump, pg_restore and pgcrypto."""
    monkeypatch.setattr(backup, "BACKUP_DIR", tmp_path / "backups")
    monkeypatch.setattr(backup, "find_tool", lambda name: Path(name))
    monkeypatch.setattr(backup, "admin_settings", lambda settings: settings)
    monkeypatch.setattr(backup, "copy_dir", lambda: None)

    def run(args, **_):
        if Path(args[0]).name == "pg_dump":
            Path(next(a for a in args if a.startswith("--file="))[len("--file="):]).write_bytes(DUMP)
            return subprocess.CompletedProcess(args, 0, "", "")
        return subprocess.CompletedProcess(args, 0, "; TABLE DATA public sales\n; TABLE DATA public tanks\n", "")

    async def pgp(settings, data, password, *, lock):
        return b"LOCKED:" + data if lock else data.removeprefix(b"LOCKED:")

    monkeypatch.setattr(backup.subprocess, "run", run)
    monkeypatch.setattr(backup, "pgp", pgp)
    client = s3()
    monkeypatch.setattr(backup, "s3_client", lambda target: client)
    settings = SimpleNamespace(db_name="fuelmanagementsystemdb", db_host="localhost", db_port=5432,
                               db_user="postgres", db_password="db-pass", db_ssl=False, supabase=False)
    return SimpleNamespace(client=client, run=lambda: asyncio.run(backup.back_up(settings, interactive=False)))


S3_ENV = {"AWS_S3_BUCKET": "parco-test-bucket", "AWS_REGION": "ap-south-1", "BACKUP_PASSWORD": "a-long-password"}


def test_only_the_locked_copy_goes_to_s3(backed_up, monkeypatch):
    settings_from(monkeypatch, S3_ENV)
    with Stubber(backed_up.client) as stub:
        stub.add_response("put_object", {}, {
            "Bucket": "parco-test-bucket", "Key": ANY, "Body": b"LOCKED:" + DUMP, "ChecksumAlgorithm": "CRC32",
            "ServerSideEncryption": "AES256", "ContentType": "application/pgp-encrypted"})
        ok, report = backed_up.run()
        stub.assert_no_pending_responses()
    assert ok, report
    assert report.startswith("Saved fuelmanagementsystemdb-") and "2 tables), checked." in report
    assert " Locked copy (checked: it unlocks) in Amazon S3 (s3://parco-test-bucket/parco-backups/" \
           "fuelmanagementsystemdb-" in report
    assert report.endswith(".dump.pgp, checked by S3).")


def test_a_failed_upload_is_reported_as_a_failure(backed_up, monkeypatch):
    settings_from(monkeypatch, S3_ENV)
    with Stubber(backed_up.client) as stub:
        stub.add_client_error("put_object", service_error_code="NoSuchBucket", http_status_code=404)
        ok, report = backed_up.run()
    assert not ok
    assert report.endswith("NOT copied to Amazon S3: there is no bucket with the name in AWS_S3_BUCKET.")
    assert len(list(backup.BACKUP_DIR.glob("*.dump"))) == 1  # the backup on this PC is kept


def test_nothing_goes_to_s3_without_a_backup_password(backed_up, monkeypatch):
    settings_from(monkeypatch, {**S3_ENV, "BACKUP_PASSWORD": ""})
    with Stubber(backed_up.client):  # any request would fail: none is expected
        ok, report = backed_up.run()
    assert ok and report.endswith("NOT copied off this PC: there is no backup password yet. Double-click "
                                  "backup_db.bat once to choose one.")


def test_a_bucket_without_a_region_is_reported(backed_up, monkeypatch):
    settings_from(monkeypatch, {"AWS_S3_BUCKET": "parco-test-bucket", "BACKUP_PASSWORD": "a-long-password"})
    ok, report = backed_up.run()
    assert not ok and "NOT copied to Amazon S3: AWS_REGION isn't set in .env" in report

import boto3
import pytest
from moto import mock_aws

from migration_toolkit import s3migrate as m

BUCKET = "migration-test"


@pytest.fixture
def source(tmp_path):
    root = tmp_path / "src"
    (root / "sub").mkdir(parents=True)
    (root / "a.txt").write_text("alpha")
    (root / "sub" / "b.bin").write_bytes(b"\x00\x01\x02" * 1000)
    return root


@pytest.fixture
def s3():
    with mock_aws():
        client = boto3.client("s3", region_name="us-east-1")
        client.create_bucket(Bucket=BUCKET)
        yield client


def test_manifest_records_sha256_and_size_for_nested_files(source):
    manifest = m.build_manifest(source)
    assert set(manifest["files"]) == {"a.txt", "sub/b.bin"}
    import hashlib
    assert manifest["files"]["a.txt"]["sha256"] == hashlib.sha256(b"alpha").hexdigest()
    assert manifest["files"]["sub/b.bin"]["size"] == 3000


def test_upload_is_idempotent_and_encrypts(source, s3):
    manifest = m.build_manifest(source)
    first = m.upload(manifest, source, BUCKET, "legacy", s3)
    second = m.upload(manifest, source, BUCKET, "legacy", s3)
    assert len(first.uploaded) == 2 and not first.skipped
    assert not second.uploaded and len(second.skipped) == 2
    head = s3.head_object(Bucket=BUCKET, Key="legacy/a.txt")
    assert head["ServerSideEncryption"] == "AES256"
    assert head["Metadata"]["sha256"] == manifest["files"]["a.txt"]["sha256"]


def test_changed_source_file_is_reuploaded_but_unchanged_is_skipped(source, s3):
    m.upload(m.build_manifest(source), source, BUCKET, "", s3)
    (source / "a.txt").write_text("alpha v2")
    res = m.upload(m.build_manifest(source), source, BUCKET, "", s3)
    assert res.uploaded == ["a.txt"] and res.skipped == ["sub/b.bin"]


def test_verify_passes_after_clean_upload_and_reports_missing_objects(source, s3):
    manifest = m.build_manifest(source)
    m.upload(manifest, source, BUCKET, "p", s3)
    assert m.verify(manifest, BUCKET, "p", s3).passed
    s3.delete_object(Bucket=BUCKET, Key="p/a.txt")
    report = m.verify(manifest, BUCKET, "p", s3)
    assert not report.passed and report.missing == ["a.txt"]


def test_deep_verify_catches_silent_corruption_that_shallow_verify_misses(source, s3):
    manifest = m.build_manifest(source)
    m.upload(manifest, source, BUCKET, "p", s3)
    # Same size, same metadata hash, different bytes: simulated bit rot.
    s3.put_object(Bucket=BUCKET, Key="p/a.txt", Body=b"ALPHA", ServerSideEncryption="AES256",
                  Metadata={"sha256": manifest["files"]["a.txt"]["sha256"]})
    assert m.verify(manifest, BUCKET, "p", s3, deep=False).passed
    deep = m.verify(manifest, BUCKET, "p", s3, deep=True)
    assert not deep.passed and deep.hash_mismatch == ["a.txt"]

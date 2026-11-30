"""Verified, idempotent S3 data migration.

Why SHA-256 in object metadata (not the ETag)?
  Multipart uploads and SSE-KMS make the S3 ETag unreliable as a content hash, so each
  object is stored with its own SHA-256 as user metadata. That lets a re-run decide
  "already uploaded" without re-reading the object, and lets `verify --deep` prove the
  bytes in S3 match the source manifest.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from botocore.exceptions import ClientError

CHUNK = 8 * 1024 * 1024
MANIFEST_VERSION = 1


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while chunk := fh.read(CHUNK):
            h.update(chunk)
    return h.hexdigest()


def build_manifest(source_dir: str | Path) -> dict:
    root = Path(source_dir)
    files = {}
    for p in sorted(root.rglob("*")):
        if p.is_file():
            rel = p.relative_to(root).as_posix()
            files[rel] = {"sha256": sha256_file(p), "size": p.stat().st_size}
    return {"version": MANIFEST_VERSION,
            "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "files": files}


def save_manifest(manifest: dict, path: str | Path) -> None:
    Path(path).write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")


def load_manifest(path: str | Path) -> dict:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if data.get("version") != MANIFEST_VERSION:
        raise ValueError(f"unsupported manifest version {data.get('version')}")
    return data


def _key(prefix: str, rel: str) -> str:
    return f"{prefix.strip('/')}/{rel}" if prefix.strip("/") else rel


@dataclass
class UploadResult:
    uploaded: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)


def upload(manifest: dict, source_dir: str | Path, bucket: str, prefix: str, client,
           sse: str = "AES256", kms_key_id: str | None = None) -> UploadResult:
    """Upload every file whose stored SHA-256 differs from the manifest. Safe to re-run."""
    root = Path(source_dir)
    result = UploadResult()
    for rel, info in manifest["files"].items():
        key = _key(prefix, rel)
        try:
            head = client.head_object(Bucket=bucket, Key=key)
            if head.get("Metadata", {}).get("sha256") == info["sha256"] and head["ContentLength"] == info["size"]:
                result.skipped.append(rel)
                continue
        except ClientError as exc:
            if exc.response["Error"]["Code"] not in ("404", "NoSuchKey", "NotFound"):
                raise
        extra = {"ServerSideEncryption": sse, "Metadata": {"sha256": info["sha256"]}}
        if sse == "aws:kms" and kms_key_id:
            extra["SSEKMSKeyId"] = kms_key_id
        client.upload_file(str(root / rel), bucket, key, ExtraArgs=extra)
        result.uploaded.append(rel)
    return result


@dataclass
class VerifyReport:
    ok: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    size_mismatch: list[str] = field(default_factory=list)
    hash_mismatch: list[str] = field(default_factory=list)
    unencrypted: list[str] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return not (self.missing or self.size_mismatch or self.hash_mismatch or self.unencrypted)


def verify(manifest: dict, bucket: str, prefix: str, client, deep: bool = False) -> VerifyReport:
    """Shallow: existence, size, stored hash, encryption. Deep: re-download and re-hash."""
    report = VerifyReport()
    for rel, info in manifest["files"].items():
        key = _key(prefix, rel)
        try:
            head = client.head_object(Bucket=bucket, Key=key)
        except ClientError as exc:
            if exc.response["Error"]["Code"] in ("404", "NoSuchKey", "NotFound"):
                report.missing.append(rel)
                continue
            raise
        if head["ContentLength"] != info["size"]:
            report.size_mismatch.append(rel)
            continue
        if not head.get("ServerSideEncryption"):
            report.unencrypted.append(rel)
            continue
        if head.get("Metadata", {}).get("sha256") != info["sha256"]:
            report.hash_mismatch.append(rel)
            continue
        if deep:
            body = client.get_object(Bucket=bucket, Key=key)["Body"]
            h = hashlib.sha256()
            for chunk in iter(lambda: body.read(CHUNK), b""):
                h.update(chunk)
            if h.hexdigest() != info["sha256"]:
                report.hash_mismatch.append(rel)
                continue
        report.ok.append(rel)
    return report

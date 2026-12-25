"""Media storage abstraction. Local filesystem by default; S3 when configured.
Rendering always happens on local disk; `persist()` copies the final file to the
configured backend and returns its durable URI."""
from __future__ import annotations

import shutil
from pathlib import Path

from .config import get_settings


class Storage:
    def persist(self, local_path: Path, key: str) -> str:  # pragma: no cover - interface
        raise NotImplementedError


class LocalStorage(Storage):
    def __init__(self, root: Path):
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)

    def persist(self, local_path: Path, key: str) -> str:
        dest = self.root / key
        dest.parent.mkdir(parents=True, exist_ok=True)
        if Path(local_path).resolve() != dest.resolve():
            shutil.copy2(local_path, dest)
        return str(dest)


class S3Storage(Storage):
    def __init__(self, bucket: str, prefix: str):
        import boto3  # optional dependency

        self.s3 = boto3.client("s3")
        self.bucket, self.prefix = bucket, prefix

    def persist(self, local_path: Path, key: str) -> str:
        k = f"{self.prefix}{key}"
        self.s3.upload_file(str(local_path), self.bucket, k)
        return f"s3://{self.bucket}/{k}"


def get_storage() -> Storage:
    st = get_settings()
    if st.storage_backend == "s3":
        return S3Storage(st.s3_bucket, st.s3_prefix)
    return LocalStorage(st.data_dir / "library")

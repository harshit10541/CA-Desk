"""Where clients upload documents.

LocalStorage serves uploads through this app (/u/<token>) and writes files
under UPLOAD_DIR. GcsStorage would hand out signed Cloud Storage URLs; it
needs google-cloud-storage and a bucket, and is optional.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Protocol


class Storage(Protocol):
    def upload_url(self, token: str) -> str: ...
    def save(self, firm_id: str, link_id: str, file_name: str, data: bytes) -> str: ...


def safe_name(name: str) -> str:
    name = Path(name).name
    return re.sub(r"[^A-Za-z0-9._-]", "_", name)[:120] or "upload"


class LocalStorage:
    def __init__(self, base_url: str, root: str) -> None:
        self.base_url = base_url.rstrip("/")
        self.root = Path(root)

    def upload_url(self, token: str) -> str:
        return f"{self.base_url}/u/{token}"

    def save(self, firm_id: str, link_id: str, file_name: str, data: bytes) -> str:
        folder = self.root / safe_name(firm_id) / safe_name(link_id)
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / safe_name(file_name)
        path.write_bytes(data)
        return str(path)


class GcsStorage:
    """Files go to gs://<bucket>/<firm>/<link>/<name>. The upload page still
    lives in this app; only the bytes go to the bucket."""

    def __init__(self, base_url: str, bucket: str, key_file: str) -> None:
        from google.cloud import storage  # optional dependency

        self.base_url = base_url.rstrip("/")
        self.bucket = storage.Client.from_service_account_json(key_file).bucket(bucket)

    def upload_url(self, token: str) -> str:
        return f"{self.base_url}/u/{token}"

    def save(self, firm_id: str, link_id: str, file_name: str, data: bytes) -> str:
        blob = self.bucket.blob(f"{safe_name(firm_id)}/{safe_name(link_id)}/{safe_name(file_name)}")
        blob.upload_from_string(data)
        return f"gs://{self.bucket.name}/{blob.name}"

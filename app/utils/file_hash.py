from __future__ import annotations

import hashlib
from pathlib import Path


def compute_file_hash(path: str | Path, *, chunk_size: int = 1024 * 1024) -> str:
    """파일 SHA-256 해시를 계산합니다."""
    digest = hashlib.sha256()
    with Path(path).open("rb") as f:
        while chunk := f.read(chunk_size):
            digest.update(chunk)
    return digest.hexdigest()

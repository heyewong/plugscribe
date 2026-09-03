from __future__ import annotations

import hashlib
import json
import os
import tempfile
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator


CHUNK_SIZE = 1024 * 1024


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def file_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(CHUNK_SIZE)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def source_metadata(path: Path) -> dict[str, Any]:
    stat = path.stat()
    return {
        "source_path": str(path.resolve()),
        "source_device_id": f"st_dev:{stat.st_dev}",
        "source_size": stat.st_size,
        "source_mtime_ns": stat.st_mtime_ns,
        "source_mtime": datetime.fromtimestamp(stat.st_mtime).astimezone().isoformat(timespec="seconds"),
    }


def metadata_signature(path: Path) -> tuple[int, int]:
    stat = path.stat()
    return stat.st_size, stat.st_mtime_ns


def atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        with temporary.open("wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def atomic_write_json(path: Path, value: Any) -> None:
    data = json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True).encode("utf-8") + b"\n"
    atomic_write_bytes(path, data)


def atomic_write_text(path: Path, value: str) -> None:
    atomic_write_bytes(path, value.encode("utf-8"))


def atomic_copy_verified(source: Path, destination: Path, expected_hash: str | None = None) -> str:
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(f".{destination.name}.{uuid.uuid4().hex}.tmp")
    digest = hashlib.sha256()
    try:
        with source.open("rb") as source_handle, temporary.open("wb") as destination_handle:
            while True:
                chunk = source_handle.read(CHUNK_SIZE)
                if not chunk:
                    break
                digest.update(chunk)
                destination_handle.write(chunk)
            destination_handle.flush()
            os.fsync(destination_handle.fileno())
        actual_hash = digest.hexdigest()
        if expected_hash and actual_hash != expected_hash:
            raise IOError(f"副本校验失败：期望 {expected_hash[:12]}，得到 {actual_hash[:12]}")
        os.replace(temporary, destination)
        return actual_hash
    finally:
        temporary.unlink(missing_ok=True)


def iter_files(root: Path, extensions: set[str] | frozenset[str]) -> Iterator[Path]:
    if not root.is_dir():
        return
    for path in sorted(root.rglob("*")):
        # macOS may add AppleDouble files such as ._260903_1603.mp3 to
        # removable FAT volumes. They are metadata, not audio recordings.
        if path.name.startswith("."):
            continue
        if path.is_file() and path.suffix.lower() in extensions:
            yield path


def short_error(error: BaseException, limit: int = 800) -> str:
    message = str(error).strip() or error.__class__.__name__
    return message[:limit]

"""Download and verify an update installer, then hand it to the operating system.

This is the second half of the self-hosted update entry: after the client sees a
newer release in the PlugScribe beta manifest, it can fetch the installer listed
for its platform, verify the exact size and SHA-256, and open it with the
platform's default handler (Inno Setup on Windows, Finder/DMG on macOS).

Guarantees:

- only ``https://release.0ma.ai`` installer URLs are accepted, and the filename
  must be a plain ``.dmg`` / ``.exe`` name;
- the payload is streamed to a ``.part`` file and only promoted after the size
  and digest match, so a truncated or tampered download never becomes runnable;
- nothing is executed silently: the caller decides when to launch, and the OS
  handler shows the normal installer/DMG UI.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any, Callable
from urllib.request import Request, urlopen

ALLOWED_HOSTS = frozenset({"release.0ma.ai"})
FILENAME_RE = re.compile(r"^[A-Za-z0-9._-]+\.(?:dmg|exe)$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
CHUNK_BYTES = 1024 * 1024
DEFAULT_TIMEOUT_SECONDS = 60.0


class InstallError(RuntimeError):
    """Raised when an installer cannot be trusted or fetched."""


def validate_installer_entry(entry: Any) -> dict[str, Any]:
    if not isinstance(entry, dict):
        raise InstallError("更新信息缺少安装包条目")
    filename = entry.get("filename")
    if not isinstance(filename, str) or not FILENAME_RE.fullmatch(filename) or Path(filename).name != filename:
        raise InstallError("安装包文件名不安全")
    url = entry.get("download_url") or entry.get("url")
    if not isinstance(url, str) or not url.startswith("https://"):
        raise InstallError("安装包地址必须是 https")
    host = url.split("/", 3)[2].split("@")[-1].split(":")[0].lower()
    if host not in ALLOWED_HOSTS:
        raise InstallError(f"安装包地址不在允许的域名内：{host}")
    size = entry.get("size")
    if not isinstance(size, int) or isinstance(size, bool) or size <= 0:
        raise InstallError("安装包大小无效")
    digest = entry.get("sha256")
    if not isinstance(digest, str) or not SHA256_RE.fullmatch(digest):
        raise InstallError("安装包校验值无效")
    return {"filename": filename, "url": url, "size": size, "sha256": digest}


def download_installer(
    entry: Any,
    target_dir: Path,
    *,
    opener: Callable[..., Any] = urlopen,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    chunk_size: int = CHUNK_BYTES,
    on_progress: Callable[[int, int], None] | None = None,
) -> Path:
    """Stream, verify and atomically place the installer; returns its path."""
    trusted = validate_installer_entry(entry)
    target_dir = Path(target_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / trusted["filename"]
    partial = target.with_name(target.name + ".part")
    request = Request(trusted["url"], headers={"Accept": "application/octet-stream", "User-Agent": "PlugScribe-updater"})
    digest = hashlib.sha256()
    received = 0
    try:
        with opener(request, timeout=timeout) as response, partial.open("wb") as handle:
            while True:
                block = response.read(chunk_size)
                if not block:
                    break
                handle.write(block)
                digest.update(block)
                received += len(block)
                if on_progress is not None:
                    on_progress(received, trusted["size"])
        if received != trusted["size"]:
            raise InstallError(f"安装包大小不符：期望 {trusted['size']}，实际 {received}")
        if digest.hexdigest() != trusted["sha256"]:
            raise InstallError("安装包校验失败，已放弃本次更新")
        partial.replace(target)
        return target
    except InstallError:
        partial.unlink(missing_ok=True)
        raise
    except OSError as error:
        partial.unlink(missing_ok=True)
        raise InstallError(f"下载安装包失败：{error}") from error


def launch_installer(path: Path, *, launcher: Callable[[Path], None]) -> None:
    if not Path(path).is_file():
        raise InstallError("安装包不存在")
    launcher(Path(path))

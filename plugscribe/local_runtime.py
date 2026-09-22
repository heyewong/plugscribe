"""Managed local Whisper runtime preparation.

The manifest is deliberately pinned. Downloads are written to a temporary
file, verified, then atomically renamed so an interrupted download can never
be treated as an installed model.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import tempfile
import urllib.request
from dataclasses import dataclass
from pathlib import Path


MODEL_REVISION = "0b364b566045a405be7225ee1e415a073e04da77"
MODEL_URL = f"https://huggingface.co/ggerganov/whisper.cpp/resolve/{MODEL_REVISION}/ggml-base.bin"
MODEL_SHA1 = "465707469ff3a37a2b9b8d8f89f2f99de7299dac"
# Whisper.cpp documents the base model as roughly 142 MiB. Reserve room for
# the complete download plus its temporary copy during atomic replacement.
MODEL_BYTES = 142 * 1024 * 1024
MODEL_DOWNLOAD_URL = MODEL_URL + "?download=true"
# Fallback only: this is a third-party Hugging Face mirror, not an official
# release host. The same pinned SHA-1 is mandatory regardless of source.
MODEL_MIRROR_URL = (
    f"https://hf-mirror.com/ggerganov/whisper.cpp/resolve/"
    f"{MODEL_REVISION}/ggml-base.bin"
)
_MODEL_CHECK_CACHE: dict[tuple[str, int, int], bool] = {}


@dataclass(frozen=True)
class RuntimeStatus:
    model_path: Path
    model_ready: bool
    bundled_tools_ready: bool
    required_bytes: int = MODEL_BYTES


def _sha1(path: Path) -> str:
    digest = hashlib.sha1()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def bundled_tools(resources: Path) -> tuple[Path, Path, Path] | None:
    root = resources / "local-runtime"
    values = (root / "whisper-cli", root / "ffmpeg", root / "ffprobe")
    return values if all(item.is_file() and os.access(item, os.X_OK) for item in values) else None


def status(model_path: Path, resources: Path) -> RuntimeStatus:
    model_ready = False
    try:
        stat = model_path.stat()
        key = (str(model_path), stat.st_size, stat.st_mtime_ns)
        if key not in _MODEL_CHECK_CACHE:
            _MODEL_CHECK_CACHE[key] = stat.st_size > 0 and _sha1(model_path) == MODEL_SHA1
        model_ready = _MODEL_CHECK_CACHE[key]
    except OSError:
        pass
    return RuntimeStatus(model_path, model_ready, bundled_tools(resources) is not None)


def install_model(model_path: Path, *, opener=urllib.request.urlopen) -> RuntimeStatus:
    # Never silently replace a user-selected model.  A verified existing file
    # is already installed; an unverified one must be moved/removed by the
    # user explicitly before retrying so a mistaken path cannot lose data.
    if model_path.is_symlink() or (model_path.exists() and not model_path.is_file()):
        raise ValueError("模型路径必须是普通文件，不能是目录或符号链接")
    if model_path.is_file():
        try:
            if model_path.stat().st_size > 0 and _sha1(model_path) == MODEL_SHA1:
                return RuntimeStatus(model_path, True, False)
        except OSError:
            pass
        raise FileExistsError(f"目标文件已存在且不是受支持的模型：{model_path}；请备份后换一个路径")
    model_path.parent.mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(model_path.parent).free
    if free < MODEL_BYTES * 2:
        raise OSError("磁盘空间不足：至少需要约 284 MiB 可用空间")
    fd, raw_tmp = tempfile.mkstemp(prefix=".ggml-base.", suffix=".part", dir=model_path.parent)
    os.close(fd)
    temporary = Path(raw_tmp)
    try:
        download_error: OSError | None = None
        downloaded = False
        for url in (MODEL_DOWNLOAD_URL, MODEL_MIRROR_URL):
            try:
                with opener(url, timeout=60) as response, temporary.open("wb") as output:
                    shutil.copyfileobj(response, output, length=1024 * 1024)
                downloaded = True
                break
            except (OSError, TimeoutError) as error:
                download_error = error
                temporary.unlink(missing_ok=True)
        if not downloaded:
            raise OSError(f"Whisper 模型下载失败（官方源及备用镜像均不可用）：{download_error}")
        if _sha1(temporary) != MODEL_SHA1:
            raise ValueError("Whisper 模型校验失败，下载文件可能已损坏")
        os.replace(temporary, model_path)
    finally:
        temporary.unlink(missing_ok=True)
    return RuntimeStatus(model_path, True, False)

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


SUPPORTED_EXTENSIONS = frozenset({".wav", ".mp3", ".m4a"})


def expand_path(value: str | Path) -> Path:
    return Path(os.path.expandvars(os.path.expanduser(str(value)))).resolve()


@dataclass(frozen=True)
class Config:
    source_dir: Path
    output_dir: Path
    app_data_dir: Path
    model_path: Path
    language: str = "zh"
    whisper_cli: str = "whisper-cli"
    ffmpeg: str = "ffmpeg"
    scan_interval_seconds: float = 10.0
    stable_window_seconds: float = 5.0
    retry_backoff_seconds: float = 5.0
    threads: int = 4
    extensions: frozenset[str] = field(default_factory=lambda: SUPPORTED_EXTENSIONS)

    @classmethod
    def from_dict(cls, values: dict[str, Any], base_dir: Path | None = None) -> "Config":
        base_dir = base_dir or Path.cwd()

        def required_path(name: str) -> Path:
            if name not in values or not str(values[name]).strip():
                raise ValueError(f"配置缺少 {name}")
            raw = Path(str(values[name]))
            return expand_path(raw if raw.is_absolute() else base_dir / raw)

        source_dir = required_path("source_dir")
        output_dir = required_path("output_dir")
        def optional_path(name: str, default: str) -> Path:
            raw = Path(str(values.get(name, default)))
            if raw.is_absolute() or str(raw).startswith("~"):
                return expand_path(raw)
            return expand_path(base_dir / raw)

        app_data_dir = optional_path("app_data_dir", "~/Library/Application Support/PlugScribe")
        model_path = optional_path("model_path", "~/Models/ggml-base.bin")
        extensions = frozenset(
            str(item).lower() if str(item).startswith(".") else f".{str(item).lower()}"
            for item in values.get("extensions", sorted(SUPPORTED_EXTENSIONS))
        )
        unsupported = extensions - SUPPORTED_EXTENSIONS
        if unsupported:
            raise ValueError(f"不支持的音频扩展名: {', '.join(sorted(unsupported))}")

        config = cls(
            source_dir=source_dir,
            output_dir=output_dir,
            app_data_dir=app_data_dir,
            model_path=model_path,
            language=str(values.get("language", "zh")),
            whisper_cli=str(values.get("whisper_cli", "whisper-cli")),
            ffmpeg=str(values.get("ffmpeg", "ffmpeg")),
            scan_interval_seconds=float(values.get("scan_interval_seconds", 10)),
            stable_window_seconds=float(values.get("stable_window_seconds", 5)),
            retry_backoff_seconds=float(values.get("retry_backoff_seconds", 5)),
            threads=int(values.get("threads", 4)),
            extensions=extensions,
        )
        if config.scan_interval_seconds <= 0:
            raise ValueError("scan_interval_seconds 必须大于 0")
        if config.stable_window_seconds < 0:
            raise ValueError("stable_window_seconds 不能小于 0")
        if config.retry_backoff_seconds < 0:
            raise ValueError("retry_backoff_seconds 不能小于 0")
        if config.threads <= 0:
            raise ValueError("threads 必须大于 0")
        return config

    @classmethod
    def load(cls, path: str | Path) -> "Config":
        config_path = expand_path(path)
        with config_path.open("r", encoding="utf-8") as handle:
            values = json.load(handle)
        if not isinstance(values, dict):
            raise ValueError("配置文件顶层必须是 JSON 对象")
        return cls.from_dict(values, base_dir=config_path.parent)


def write_example(path: str | Path) -> Path:
    target = expand_path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    example = {
        "source_dir": str(expand_path("~/Music/PlugScribe-inbox")),
        "output_dir": str(expand_path("~/Documents/PlugScribe")),
        "app_data_dir": str(expand_path("~/Library/Application Support/PlugScribe")),
        "model_path": str(expand_path("~/Models/ggml-base.bin")),
        "language": "zh",
        "whisper_cli": "whisper-cli",
        "ffmpeg": "ffmpeg",
        "scan_interval_seconds": 10,
        "stable_window_seconds": 5,
        "retry_backoff_seconds": 5,
        "threads": 4,
    }
    with target.open("w", encoding="utf-8") as handle:
        json.dump(example, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    return target

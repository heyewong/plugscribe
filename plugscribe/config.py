from __future__ import annotations

import json
import ipaddress
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit


SUPPORTED_EXTENSIONS = frozenset({".wav", ".mp3", ".m4a"})
SUPPORTED_TRANSCRIPTION_PROVIDERS = frozenset({"local", "minimax"})
SUPPORTED_OUTPUT_FORMATS = frozenset({"markdown", "txt", "srt"})
SUPPORTED_MINIMAX_CHUNKING = frozenset({"fixed", "silence"})
SUPPORTED_MINIMAX_ENDPOINT_PROFILES = frozenset({"minimax", "stt-hub"})
STT_HUB_MODEL_ALIASES = {"asr-1.0": "whisperx-large-v3"}


def _is_private_or_tailscale_host(host: str) -> bool:
    """Return whether an stt-hub host is in a non-public address space.

    stt-hub is an explicitly opt-in private integration.  IP literals are
    checked locally so an HTTP endpoint cannot silently be pointed at a
    public service; the two reserved DNS suffixes cover Tailscale and local
    network names without doing a DNS lookup during config validation.
    """
    normalized = host.rstrip(".").lower()
    if normalized in {"localhost"} or normalized.endswith((".local", ".ts.net")):
        return True
    try:
        address = ipaddress.ip_address(normalized)
    except ValueError:
        return False
    # 100.64.0.0/10 is Tailscale's usual CGNAT range, which Python's
    # ipaddress module intentionally does not classify as private.
    tailscale_range = ipaddress.ip_network("100.64.0.0/10")
    return address.is_private or address.is_loopback or address.is_link_local or address in tailscale_range


def validate_minimax_endpoint(endpoint: str, profile: str = "minimax") -> str:
    """Validate and return a transcription endpoint.

    The default MiniMax profile remains HTTPS-only.  HTTP is permitted only
    for an explicitly selected stt-hub profile and a private/Tailscale host.
    """
    if profile not in SUPPORTED_MINIMAX_ENDPOINT_PROFILES:
        raise ValueError(f"不支持的 MiniMax 接口配置：{profile}")
    parsed = urlsplit(endpoint)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("MiniMax 接口地址必须是有效的 HTTP(S) URL")
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("转录接口地址不能包含用户信息、查询参数或片段")
    if profile == "minimax" and parsed.scheme != "https":
        raise ValueError("MiniMax 接口地址必须使用 HTTPS")
    if profile == "stt-hub" and not _is_private_or_tailscale_host(parsed.hostname):
        raise ValueError("stt-hub 接口地址必须指向私网或 Tailscale 主机")
    return endpoint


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
    transcription_provider: str = "local"
    minimax_api_key_file: Path | None = None
    minimax_model: str = "asr-1.0"
    minimax_endpoint: str = "https://api.minimaxi.com/v1/speech_to_text"
    minimax_endpoint_profile: str = "minimax"
    minimax_chunk_seconds: int = 120
    minimax_chunking: str = "silence"
    minimax_overlap_seconds: float = 2.0
    minimax_silence_threshold_db: float = -35.0
    minimax_silence_duration: float = 0.45
    output_formats: frozenset[str] = field(default_factory=lambda: frozenset({"markdown", "txt", "srt"}))
    include_timestamps: bool = True
    include_speakers: bool = True

    def to_dict(self) -> dict[str, Any]:
        """Return the persisted, non-secret application settings."""
        return {
            "config_version": 2,
            "source_dir": str(self.source_dir),
            "output_dir": str(self.output_dir),
            "app_data_dir": str(self.app_data_dir),
            "model_path": str(self.model_path),
            "language": self.language,
            "whisper_cli": self.whisper_cli,
            "ffmpeg": self.ffmpeg,
            "scan_interval_seconds": self.scan_interval_seconds,
            "stable_window_seconds": self.stable_window_seconds,
            "retry_backoff_seconds": self.retry_backoff_seconds,
            "threads": self.threads,
            "extensions": sorted(self.extensions),
            "transcription_provider": self.transcription_provider,
            "minimax_api_key_file": str(self.minimax_api_key_file) if self.minimax_api_key_file else "",
            "minimax_model": self.minimax_model,
            "minimax_endpoint": self.minimax_endpoint,
            "minimax_endpoint_profile": self.minimax_endpoint_profile,
            "minimax_chunk_seconds": self.minimax_chunk_seconds,
            "minimax_chunking": self.minimax_chunking,
            "minimax_overlap_seconds": self.minimax_overlap_seconds,
            "minimax_silence_threshold_db": self.minimax_silence_threshold_db,
            "minimax_silence_duration": self.minimax_silence_duration,
            "output_formats": sorted(self.output_formats),
            "include_timestamps": self.include_timestamps,
            "include_speakers": self.include_speakers,
        }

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

        def optional_file(name: str) -> Path | None:
            raw_value = values.get(name)
            if raw_value is None or not str(raw_value).strip():
                return None
            raw = Path(str(raw_value))
            return expand_path(raw if raw.is_absolute() or str(raw).startswith("~") else base_dir / raw)

        extensions = frozenset(
            str(item).lower() if str(item).startswith(".") else f".{str(item).lower()}"
            for item in values.get("extensions", sorted(SUPPORTED_EXTENSIONS))
        )
        unsupported = extensions - SUPPORTED_EXTENSIONS
        if unsupported:
            raise ValueError(f"不支持的音频扩展名: {', '.join(sorted(unsupported))}")

        provider = str(values.get("transcription_provider", values.get("provider", "local"))).strip().lower()
        if provider not in SUPPORTED_TRANSCRIPTION_PROVIDERS:
            raise ValueError(f"不支持的转录工具: {provider}")
        output_formats = frozenset(str(item).strip().lower() for item in values.get(
            "output_formats", sorted(SUPPORTED_OUTPUT_FORMATS)
        ) if str(item).strip())
        unsupported_formats = output_formats - SUPPORTED_OUTPUT_FORMATS
        if unsupported_formats:
            raise ValueError(f"不支持的输出格式: {', '.join(sorted(unsupported_formats))}")
        if not output_formats:
            raise ValueError("至少选择一种输出格式")
        endpoint_profile = str(values.get("minimax_endpoint_profile", "minimax")).strip().lower()
        endpoint = str(values.get("minimax_endpoint", "https://api.minimaxi.com/v1/speech_to_text")).strip()
        validate_minimax_endpoint(endpoint, endpoint_profile)
        chunking = str(values.get("minimax_chunking", "silence")).strip().lower()
        if chunking not in SUPPORTED_MINIMAX_CHUNKING:
            raise ValueError(f"不支持的 MiniMax 切片方式：{chunking}")

        def boolean(name: str, default: bool) -> bool:
            value = values.get(name, default)
            if isinstance(value, str):
                return value.strip().lower() in {"1", "true", "yes", "on", "是"}
            return bool(value)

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
            transcription_provider=provider,
            minimax_api_key_file=optional_file("minimax_api_key_file"),
            minimax_model=str(values.get("minimax_model", "asr-1.0")).strip() or "asr-1.0",
            minimax_endpoint=endpoint,
            minimax_endpoint_profile=endpoint_profile,
            minimax_chunk_seconds=int(values.get("minimax_chunk_seconds", 120)),
            minimax_chunking=chunking,
            minimax_overlap_seconds=float(values.get("minimax_overlap_seconds", 2)),
            minimax_silence_threshold_db=float(values.get("minimax_silence_threshold_db", -35)),
            minimax_silence_duration=float(values.get("minimax_silence_duration", 0.45)),
            output_formats=output_formats,
            include_timestamps=boolean("include_timestamps", True),
            include_speakers=boolean("include_speakers", True),
        )
        if config.scan_interval_seconds <= 0:
            raise ValueError("scan_interval_seconds 必须大于 0")
        if config.stable_window_seconds < 0:
            raise ValueError("stable_window_seconds 不能小于 0")
        if config.retry_backoff_seconds < 0:
            raise ValueError("retry_backoff_seconds 不能小于 0")
        if config.threads <= 0:
            raise ValueError("threads 必须大于 0")
        if not 30 <= config.minimax_chunk_seconds <= 480:
            raise ValueError("minimax_chunk_seconds 必须在 30 到 480 秒之间")
        if not 0 <= config.minimax_overlap_seconds <= 10:
            raise ValueError("minimax_overlap_seconds 必须在 0 到 10 秒之间")
        if not -60 <= config.minimax_silence_threshold_db <= -10:
            raise ValueError("minimax_silence_threshold_db 必须在 -60 到 -10 之间")
        if not 0.1 <= config.minimax_silence_duration <= 5:
            raise ValueError("minimax_silence_duration 必须在 0.1 到 5 秒之间")
        return config

    @classmethod
    def load(cls, path: str | Path) -> "Config":
        config_path = expand_path(path)
        with config_path.open("r", encoding="utf-8") as handle:
            values = json.load(handle)
        if not isinstance(values, dict):
            raise ValueError("配置文件顶层必须是 JSON 对象")
        return cls.from_dict(values, base_dir=config_path.parent)


def load_optional(path: str | Path) -> tuple[Config | None, str | None]:
    """Load an app config without turning first launch into a traceback."""
    target = expand_path(path)
    if not target.exists():
        return None, None
    try:
        return Config.load(target), None
    except (OSError, ValueError, TypeError, json.JSONDecodeError) as error:
        return None, str(error) or "配置文件无法读取"


def write_example(path: str | Path) -> Path:
    target = expand_path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    example = {
        "config_version": 2,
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
        "transcription_provider": "local",
        "minimax_api_key_file": "",
        "minimax_model": "asr-1.0",
        "minimax_endpoint": "https://api.minimaxi.com/v1/speech_to_text",
        "minimax_endpoint_profile": "minimax",
        "minimax_chunk_seconds": 120,
        "minimax_chunking": "silence",
        "minimax_overlap_seconds": 2,
        "minimax_silence_threshold_db": -35,
        "minimax_silence_duration": 0.45,
        "output_formats": ["markdown", "txt", "srt"],
        "include_timestamps": True,
        "include_speakers": True,
    }
    with target.open("w", encoding="utf-8") as handle:
        json.dump(example, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    return target

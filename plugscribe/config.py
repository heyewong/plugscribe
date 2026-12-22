from __future__ import annotations

import json
import ipaddress
import math
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from . import channels, platform_support
from .references import is_valid_library_id


SUPPORTED_EXTENSIONS = frozenset({".wav", ".mp3", ".m4a"})
SUPPORTED_TRANSCRIPTION_PROVIDERS = frozenset({"local", "minimax", "stt-hub"})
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


def _event_hook_bool(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on", "是"}
    return bool(value)


@dataclass(frozen=True)
class EventHookConfig:
    """Optional local event-hook delivery settings.

    The block is disabled by default.  Delivery targets are explicit: a local
    command and/or an HTTP(S) webhook.  Plain HTTP is restricted to loopback
    hosts unless the operator deliberately allows a remote target.
    """

    enabled: bool = False
    events: tuple[str, ...] = ("transcription.completed",)
    webhook_url: str | None = None
    command: tuple[str, ...] = ()
    timeout_seconds: float = 5.0
    allow_remote_webhook: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.events, tuple):
            object.__setattr__(self, "events", tuple(self.events))
        if not isinstance(self.command, tuple):
            object.__setattr__(self, "command", tuple(self.command))
        try:
            timeout = float(self.timeout_seconds)
        except (TypeError, ValueError) as error:
            raise ValueError("event_hook.timeout_seconds 必须是数字") from error
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("event_hook.timeout_seconds 必须大于 0")
        object.__setattr__(self, "timeout_seconds", timeout)

    @classmethod
    def from_dict(cls, value: Any) -> "EventHookConfig":
        if value is None:
            return cls()
        if not isinstance(value, dict):
            raise ValueError("event_hook 必须是 JSON 对象")
        raw_events = value.get("events", ["transcription.completed"])
        if isinstance(raw_events, str) or not isinstance(raw_events, (list, tuple)):
            raise ValueError("event_hook.events 必须是字符串列表")
        events: list[str] = []
        for item in raw_events:
            if not isinstance(item, str) or not item.strip():
                raise ValueError("event_hook.events 的每一项都必须是非空字符串")
            if item.strip() not in events:
                events.append(item.strip())
        raw_command = value.get("command", [])
        if raw_command is None:
            raw_command = []
        if isinstance(raw_command, str) or not isinstance(raw_command, (list, tuple)):
            raise ValueError("event_hook.command 必须是字符串列表，不能用 shell 字符串")
        command: list[str] = []
        for item in raw_command:
            if not isinstance(item, str) or not item:
                raise ValueError("event_hook.command 的每一项都必须是非空字符串")
            command.append(item)
        raw_url = value.get("webhook_url")
        if raw_url is None:
            webhook_url = None
        elif not isinstance(raw_url, str):
            raise ValueError("event_hook.webhook_url 必须是字符串")
        else:
            webhook_url = raw_url.strip() or None
        return cls(
            enabled=_event_hook_bool(value.get("enabled", False)),
            events=tuple(events),
            webhook_url=webhook_url,
            command=tuple(command),
            timeout_seconds=float(value.get("timeout_seconds", 5.0)),
            allow_remote_webhook=_event_hook_bool(value.get("allow_remote_webhook", False)),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "events": list(self.events),
            "webhook_url": self.webhook_url or "",
            "command": list(self.command),
            "timeout_seconds": self.timeout_seconds,
            "allow_remote_webhook": self.allow_remote_webhook,
        }


@dataclass(frozen=True)
class McpConfig:
    """Read-only local MCP server settings.  Disabled by default."""

    enabled: bool = False
    allowed_library_ids: tuple[str, ...] = ()
    api_base_url: str = "http://127.0.0.1:8765"
    max_transcript_chars: int = 20000

    def __post_init__(self) -> None:
        if not isinstance(self.allowed_library_ids, tuple):
            object.__setattr__(self, "allowed_library_ids", tuple(self.allowed_library_ids))
        url = str(self.api_base_url).strip().rstrip("/")
        parsed = urlsplit(url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ValueError("mcp.api_base_url 必须是有效的 HTTP(S) URL")
        if parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError("mcp.api_base_url 不能包含用户信息、查询参数或片段")
        object.__setattr__(self, "api_base_url", url)
        try:
            maximum = int(self.max_transcript_chars)
        except (TypeError, ValueError) as error:
            raise ValueError("mcp.max_transcript_chars 必须是整数") from error
        if maximum < 1:
            raise ValueError("mcp.max_transcript_chars 必须大于 0")
        object.__setattr__(self, "max_transcript_chars", maximum)

    @classmethod
    def from_dict(cls, value: Any) -> "McpConfig":
        if value is None:
            return cls()
        if not isinstance(value, dict):
            raise ValueError("mcp 必须是 JSON 对象")
        raw_ids = value.get("allowed_library_ids", [])
        if isinstance(raw_ids, str) or not isinstance(raw_ids, (list, tuple)):
            raise ValueError("mcp.allowed_library_ids 必须是字符串列表")
        allowed: list[str] = []
        for item in raw_ids:
            if not isinstance(item, str) or not is_valid_library_id(item.strip()):
                raise ValueError("mcp.allowed_library_ids 中有无效的 library_id")
            if item.strip() not in allowed:
                allowed.append(item.strip())
        return cls(
            enabled=_event_hook_bool(value.get("enabled", False)),
            allowed_library_ids=tuple(allowed),
            api_base_url=str(value.get("api_base_url", "http://127.0.0.1:8765")),
            max_transcript_chars=value.get("max_transcript_chars", 20000),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "allowed_library_ids": list(self.allowed_library_ids),
            "api_base_url": self.api_base_url,
            "max_transcript_chars": self.max_transcript_chars,
        }


@dataclass(frozen=True)
class Config:
    source_dir: Path
    output_dir: Path
    app_data_dir: Path
    model_path: Path
    language: str = "zh"
    ui_language: str = "zh-CN"
    whisper_cli: str = "whisper-cli"
    ffmpeg: str = "ffmpeg"
    scan_interval_seconds: float = 10.0
    stable_window_seconds: float = 5.0
    retry_backoff_seconds: float = 5.0
    # Pausing only stops the transcription stage; imports still complete so a
    # recorder can be ejected safely.
    auto_transcribe: bool = True
    # Hardware identities explicitly authorized for automatic scanning.
    # ``None`` marks a legacy config that predates volume authorization; its
    # configured sources are trusted as-is and the list is written on the next
    # settings save.
    authorized_volumes: tuple[str, ...] | None = None
    threads: int = 4
    extensions: frozenset[str] = field(default_factory=lambda: SUPPORTED_EXTENSIONS)
    transcription_provider: str = "local"
    # Shared preprocessing for every provider, independent of cut placement.
    skip_silence: bool = True
    silence_skip_threshold_db: float = -35.0
    silence_skip_min_seconds: float = 5.0
    # Keep credentials separate even though both remote adapters share the
    # same MiniMaxTranscriber implementation internally.
    minimax_api_key_file: Path | None = None
    stt_hub_api_key_file: Path | None = None
    minimax_model: str = "asr-1.0"
    minimax_endpoint: str = "https://api.minimaxi.com/v1/speech_to_text"
    minimax_endpoint_profile: str = "minimax"
    # Long-recording defaults are provider-specific.  The official MiniMax
    # endpoint benefits from a larger context window, while stt-hub is more
    # reliable on the shorter baseline for this adapter.
    minimax_chunk_seconds: int = 240
    minimax_chunking: str = "silence"
    minimax_overlap_seconds: float = 8.0
    minimax_silence_threshold_db: float = -35.0
    minimax_silence_duration: float = 0.45
    stt_hub_chunk_seconds: int = 120
    stt_hub_chunking: str = "silence"
    stt_hub_overlap_seconds: float = 2.0
    stt_hub_silence_threshold_db: float = -35.0
    stt_hub_silence_duration: float = 0.45
    output_formats: frozenset[str] = field(default_factory=lambda: frozenset({"markdown", "txt", "srt"}))
    include_timestamps: bool = True
    include_speakers: bool = True
    local_diarization: bool = True
    diarization_num_speakers: int = 0
    title_enabled: bool = False
    title_provider: str = "deepseek"
    title_model: str = "deepseek-flash"
    # ``None`` means the config predates channels; the app infers beta/stable
    # from the installed version and persists the choice on first write.
    update_channel: str | None = None
    # ``source_dir`` remains the compatibility spelling.  New configs may
    # provide ``sources``; source_dirs is normalized in __post_init__.
    sources: tuple[Path, ...] = ()
    # Optional, default-off local event delivery.  The core only emits thin
    # references; external adapters live outside the application package.
    event_hook: EventHookConfig = field(default_factory=EventHookConfig)
    mcp: McpConfig = field(default_factory=McpConfig)

    def __post_init__(self) -> None:
        if self.ui_language not in {"zh-CN", "en"}:
            raise ValueError("ui_language 必须是 zh-CN 或 en")
        if self.update_channel is not None:
            object.__setattr__(self, "update_channel", channels.validate(self.update_channel))
        if not 0 <= self.diarization_num_speakers <= 20:
            raise ValueError("说话人数必须在 0–20 之间，0 表示自动估计")
        normalized = tuple(expand_path(item) for item in (self.sources or (self.source_dir,)))
        if not normalized:
            normalized = (expand_path(self.source_dir),)
        object.__setattr__(self, "sources", normalized)
        # The first source remains the legacy field used by older callers.
        object.__setattr__(self, "source_dir", normalized[0])

    @property
    def source_dirs(self) -> tuple[Path, ...]:
        return self.sources

    def to_dict(self) -> dict[str, Any]:
        """Return the persisted, non-secret application settings."""
        values = {
            "config_version": 3,
            "source_dir": str(self.source_dir),
            "sources": [str(item) for item in self.sources],
            "output_dir": str(self.output_dir),
            "app_data_dir": str(self.app_data_dir),
            "model_path": str(self.model_path),
            "language": self.language,
            "ui_language": self.ui_language,
            "whisper_cli": self.whisper_cli,
            "ffmpeg": self.ffmpeg,
            "scan_interval_seconds": self.scan_interval_seconds,
            "stable_window_seconds": self.stable_window_seconds,
            "retry_backoff_seconds": self.retry_backoff_seconds,
            "auto_transcribe": self.auto_transcribe,
            "threads": self.threads,
            "extensions": sorted(self.extensions),
            "transcription_provider": self.transcription_provider,
            "skip_silence": self.skip_silence,
            "silence_skip_threshold_db": self.silence_skip_threshold_db,
            "silence_skip_min_seconds": self.silence_skip_min_seconds,
            "minimax_model": self.minimax_model,
            "minimax_endpoint": self.minimax_endpoint,
            "minimax_endpoint_profile": self.minimax_endpoint_profile,
            "minimax_chunk_seconds": self.minimax_chunk_seconds,
            "minimax_chunking": self.minimax_chunking,
            "minimax_overlap_seconds": self.minimax_overlap_seconds,
            "minimax_silence_threshold_db": self.minimax_silence_threshold_db,
            "minimax_silence_duration": self.minimax_silence_duration,
            "stt_hub_chunk_seconds": self.stt_hub_chunk_seconds,
            "stt_hub_chunking": self.stt_hub_chunking,
            "stt_hub_overlap_seconds": self.stt_hub_overlap_seconds,
            "stt_hub_silence_threshold_db": self.stt_hub_silence_threshold_db,
            "stt_hub_silence_duration": self.stt_hub_silence_duration,
            "output_formats": sorted(self.output_formats),
            "include_timestamps": self.include_timestamps,
            "include_speakers": self.include_speakers,
            "local_diarization": self.local_diarization,
            "diarization_num_speakers": self.diarization_num_speakers,
            "title_enabled": self.title_enabled,
            "title_provider": self.title_provider,
            "title_model": self.title_model,
            "event_hook": self.event_hook.to_dict(),
            "mcp": self.mcp.to_dict(),
        }
        if self.authorized_volumes is not None:
            values["authorized_volumes"] = sorted(set(self.authorized_volumes))
        # Windows beta.3 stores both remote credentials in Credential Manager.
        # Do not even persist legacy token-file paths in a Windows config;
        # older macOS installations still round-trip these compatibility
        # fields until they migrate to Keychain.
        if not platform_support.is_windows():
            values.update({
                "minimax_api_key_file": str(self.minimax_api_key_file) if self.minimax_api_key_file else "",
                "stt_hub_api_key_file": str(self.stt_hub_api_key_file) if self.stt_hub_api_key_file else "",
            })
        if self.update_channel is not None:
            values["update_channel"] = self.update_channel
        return values

    @classmethod
    def from_dict(cls, values: dict[str, Any], base_dir: Path | None = None) -> "Config":
        base_dir = base_dir or Path.cwd()

        def required_path(name: str) -> Path:
            if name not in values or not str(values[name]).strip():
                raise ValueError(f"配置缺少 {name}")
            raw = Path(str(values[name]))
            return expand_path(raw if raw.is_absolute() else base_dir / raw)

        raw_sources = values.get("sources")
        source_paths: list[Path] = []
        if isinstance(raw_sources, (list, tuple)):
            for item in raw_sources:
                raw = item.get("root_path") if isinstance(item, dict) else item
                if raw is None or not str(raw).strip():
                    continue
                candidate = Path(str(raw))
                source_paths.append(expand_path(candidate if candidate.is_absolute() else base_dir / candidate))
        source_dir = source_paths[0] if source_paths else required_path("source_dir")
        output_dir = required_path("output_dir")
        def optional_path(name: str, default: str) -> Path:
            raw = Path(str(values.get(name, default)))
            if raw.is_absolute() or str(raw).startswith("~"):
                return expand_path(raw)
            return expand_path(base_dir / raw)

        app_data_dir = optional_path("app_data_dir", str(platform_support.default_app_data_dir()))
        model_path = optional_path("model_path", str(platform_support.default_model_path()))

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

        default_provider = platform_support.default_provider()
        raw_provider = str(values.get("transcription_provider", values.get("provider", default_provider))).strip().lower()
        if raw_provider not in SUPPORTED_TRANSCRIPTION_PROVIDERS:
            raise ValueError(f"不支持的转录工具: {raw_provider}")
        # The remote adapters share one implementation.  Accepting the
        # explicit user-facing ``stt-hub`` id here keeps API callers from
        # needing to know about the legacy endpoint-profile representation.
        provider = "minimax" if raw_provider == "stt-hub" else raw_provider
        if provider not in SUPPORTED_TRANSCRIPTION_PROVIDERS:
            raise ValueError(f"不支持的转录工具: {provider}")
        if not platform_support.supported_transcription_provider(raw_provider):
            raise ValueError("Windows 版只支持 MiniMax 与 stt-hub 远程转录")
        output_formats = frozenset(str(item).strip().lower() for item in values.get(
            "output_formats", sorted(SUPPORTED_OUTPUT_FORMATS)
        ) if str(item).strip())
        unsupported_formats = output_formats - SUPPORTED_OUTPUT_FORMATS
        if unsupported_formats:
            raise ValueError(f"不支持的输出格式: {', '.join(sorted(unsupported_formats))}")
        if not output_formats:
            raise ValueError("至少选择一种输出格式")
        title_provider = str(values.get("title_provider", "deepseek")).strip().lower() or "deepseek"
        if title_provider not in {"deepseek"}:
            raise ValueError(f"不支持的标题服务: {title_provider}")
        endpoint_profile = str(values.get(
            "minimax_endpoint_profile", "stt-hub" if raw_provider == "stt-hub" else "minimax"
        )).strip().lower()
        default_endpoint = (
            "http://localhost:8188/v1/speech_to_text"
            if endpoint_profile == "stt-hub"
            else "https://api.minimaxi.com/v1/speech_to_text"
        )
        endpoint = str(values.get("minimax_endpoint", default_endpoint)).strip()
        validate_minimax_endpoint(endpoint, endpoint_profile)
        # Before provider-specific settings existed, the ``minimax_*`` keys
        # represented whichever remote profile was active.  Keep those
        # values when loading an old file, then persist the migrated values in
        # the new provider-specific keys.
        legacy_chunk_seconds = int(values.get("minimax_chunk_seconds", 240))
        legacy_chunking = str(values.get("minimax_chunking", "silence")).strip().lower()
        legacy_overlap_seconds = float(values.get("minimax_overlap_seconds", 8))
        legacy_silence_threshold_db = float(values.get("minimax_silence_threshold_db", -35))
        legacy_silence_duration = float(values.get("minimax_silence_duration", 0.45))
        legacy_schema = not any(key.startswith("stt_hub_") for key in values)

        def provider_setting(
            name: str,
            legacy_name: str,
            legacy_value: Any,
            default: Any,
            *,
            legacy_active: bool,
        ) -> Any:
            if not legacy_schema and name in values:
                return values[name]
            return legacy_value if legacy_active and legacy_name in values else default

        minimax_chunk_seconds = int(
            provider_setting("minimax_chunk_seconds", "minimax_chunk_seconds", legacy_chunk_seconds, 240, legacy_active=legacy_schema and provider == "minimax" and endpoint_profile == "minimax")
        )
        minimax_chunking = str(
            provider_setting("minimax_chunking", "minimax_chunking", legacy_chunking, "silence", legacy_active=legacy_schema and provider == "minimax" and endpoint_profile == "minimax")
        ).strip().lower()
        minimax_overlap_seconds = float(
            provider_setting("minimax_overlap_seconds", "minimax_overlap_seconds", legacy_overlap_seconds, 8, legacy_active=legacy_schema and provider == "minimax" and endpoint_profile == "minimax")
        )
        minimax_silence_threshold_db = float(
            provider_setting("minimax_silence_threshold_db", "minimax_silence_threshold_db", legacy_silence_threshold_db, -35, legacy_active=legacy_schema and provider == "minimax" and endpoint_profile == "minimax")
        )
        minimax_silence_duration = float(
            provider_setting("minimax_silence_duration", "minimax_silence_duration", legacy_silence_duration, 0.45, legacy_active=legacy_schema and provider == "minimax" and endpoint_profile == "minimax")
        )
        stt_hub_chunk_seconds = int(
            provider_setting("stt_hub_chunk_seconds", "minimax_chunk_seconds", legacy_chunk_seconds, 120, legacy_active=legacy_schema and provider == "minimax" and endpoint_profile == "stt-hub")
        )
        stt_hub_chunking = str(
            provider_setting("stt_hub_chunking", "minimax_chunking", legacy_chunking, "silence", legacy_active=legacy_schema and provider == "minimax" and endpoint_profile == "stt-hub")
        ).strip().lower()
        stt_hub_overlap_seconds = float(
            provider_setting("stt_hub_overlap_seconds", "minimax_overlap_seconds", legacy_overlap_seconds, 2, legacy_active=legacy_schema and provider == "minimax" and endpoint_profile == "stt-hub")
        )
        stt_hub_silence_threshold_db = float(
            provider_setting("stt_hub_silence_threshold_db", "minimax_silence_threshold_db", legacy_silence_threshold_db, -35, legacy_active=legacy_schema and provider == "minimax" and endpoint_profile == "stt-hub")
        )
        stt_hub_silence_duration = float(
            provider_setting("stt_hub_silence_duration", "minimax_silence_duration", legacy_silence_duration, 0.45, legacy_active=legacy_schema and provider == "minimax" and endpoint_profile == "stt-hub")
        )
        for label, value in (("MiniMax", minimax_chunking), ("stt-hub", stt_hub_chunking)):
            if value not in SUPPORTED_MINIMAX_CHUNKING:
                raise ValueError(f"不支持的 {label} 切片方式：{value}")

        raw_authorized = values.get("authorized_volumes")
        if raw_authorized is None:
            authorized_volumes: tuple[str, ...] | None = None
        else:
            if not isinstance(raw_authorized, (list, tuple)):
                raise ValueError("authorized_volumes 必须是字符串列表")
            authorized_volumes = tuple(dict.fromkeys(
                str(item).strip() for item in raw_authorized if str(item).strip()
            ))

        def boolean(name: str, default: bool) -> bool:
            value = values.get(name, default)
            if isinstance(value, str):
                return value.strip().lower() in {"1", "true", "yes", "on", "是"}
            return bool(value)

        legacy_key_file = optional_file("minimax_api_key_file")
        if "stt_hub_api_key_file" in values:
            stt_hub_api_key_file = optional_file("stt_hub_api_key_file")
            minimax_api_key_file = legacy_key_file
        elif provider == "minimax" and endpoint_profile == "stt-hub":
            # Older configurations used minimax_api_key_file for whichever
            # remote profile was active. Migrate that value to stt-hub when
            # the old file clearly says that stt-hub is active.
            stt_hub_api_key_file = legacy_key_file
            minimax_api_key_file = None
        else:
            stt_hub_api_key_file = None
            minimax_api_key_file = legacy_key_file

        config = cls(
            source_dir=source_dir,
            output_dir=output_dir,
            app_data_dir=app_data_dir,
            model_path=model_path,
            language=str(values.get("language", "zh")),
            ui_language=str(values.get("ui_language", "zh-CN")),
            whisper_cli=str(values.get("whisper_cli", "whisper-cli")),
            ffmpeg=str(values.get("ffmpeg", "ffmpeg")),
            scan_interval_seconds=float(values.get("scan_interval_seconds", 10)),
            stable_window_seconds=float(values.get("stable_window_seconds", 5)),
            retry_backoff_seconds=float(values.get("retry_backoff_seconds", 5)),
            auto_transcribe=boolean("auto_transcribe", True),
            authorized_volumes=authorized_volumes,
            threads=int(values.get("threads", 4)),
            extensions=extensions,
            transcription_provider=provider,
            skip_silence=boolean("skip_silence", True),
            silence_skip_threshold_db=float(values.get("silence_skip_threshold_db", -35)),
            silence_skip_min_seconds=float(values.get("silence_skip_min_seconds", 5)),
            minimax_api_key_file=minimax_api_key_file,
            stt_hub_api_key_file=stt_hub_api_key_file,
            minimax_model=str(values.get("minimax_model", "asr-1.0")).strip() or "asr-1.0",
            minimax_endpoint=endpoint,
            minimax_endpoint_profile=endpoint_profile,
            minimax_chunk_seconds=minimax_chunk_seconds,
            minimax_chunking=minimax_chunking,
            minimax_overlap_seconds=minimax_overlap_seconds,
            minimax_silence_threshold_db=minimax_silence_threshold_db,
            minimax_silence_duration=minimax_silence_duration,
            stt_hub_chunk_seconds=stt_hub_chunk_seconds,
            stt_hub_chunking=stt_hub_chunking,
            stt_hub_overlap_seconds=stt_hub_overlap_seconds,
            stt_hub_silence_threshold_db=stt_hub_silence_threshold_db,
            stt_hub_silence_duration=stt_hub_silence_duration,
            output_formats=output_formats,
            include_timestamps=boolean("include_timestamps", True),
            local_diarization=bool(values.get("local_diarization", True)),
            diarization_num_speakers=int(values.get("diarization_num_speakers", 0)),
            include_speakers=boolean("include_speakers", True),
            title_enabled=boolean("title_enabled", False),
            title_provider=title_provider,
            title_model=str(values.get("title_model", "deepseek-flash")).strip() or "deepseek-flash",
            update_channel=(
                channels.validate(str(values["update_channel"]))
                if values.get("update_channel")
                else None
            ),
            sources=tuple(source_paths) if source_paths else (source_dir,),
            event_hook=EventHookConfig.from_dict(values.get("event_hook")),
            mcp=McpConfig.from_dict(values.get("mcp")),
        )
        if config.scan_interval_seconds <= 0:
            raise ValueError("scan_interval_seconds 必须大于 0")
        if config.stable_window_seconds < 0:
            raise ValueError("stable_window_seconds 不能小于 0")
        if config.retry_backoff_seconds < 0:
            raise ValueError("retry_backoff_seconds 不能小于 0")
        if config.threads <= 0:
            raise ValueError("threads 必须大于 0")
        for label, chunk_seconds, overlap_seconds, threshold_db, silence_duration in (
            ("minimax", config.minimax_chunk_seconds, config.minimax_overlap_seconds, config.minimax_silence_threshold_db, config.minimax_silence_duration),
            ("stt_hub", config.stt_hub_chunk_seconds, config.stt_hub_overlap_seconds, config.stt_hub_silence_threshold_db, config.stt_hub_silence_duration),
        ):
            if not 30 <= chunk_seconds <= 480:
                raise ValueError(f"{label}_chunk_seconds 必须在 30 到 480 秒之间")
            if not 0 <= overlap_seconds <= 10:
                raise ValueError(f"{label}_overlap_seconds 必须在 0 到 10 秒之间")
            if not -60 <= threshold_db <= -10:
                raise ValueError(f"{label}_silence_threshold_db 必须在 -60 到 -10 之间")
            if not 0.1 <= silence_duration <= 5:
                raise ValueError(f"{label}_silence_duration 必须在 0.1 到 5 秒之间")
        if not -80 <= config.silence_skip_threshold_db <= -30:
            raise ValueError("silence_skip_threshold_db 必须在 -80 到 -30 之间")
        if not 1 <= config.silence_skip_min_seconds <= 60:
            raise ValueError("silence_skip_min_seconds 必须在 1 到 60 秒之间")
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
    source_default = Path.home() / "Music" / "PlugScribe-inbox"
    example = {
        "config_version": 3,
        "source_dir": str(expand_path(source_default)),
        "sources": [str(expand_path(source_default))],
        "output_dir": str(expand_path(platform_support.default_library_dir())),
        "app_data_dir": str(expand_path(platform_support.default_app_data_dir())),
        "model_path": str(expand_path(platform_support.default_model_path())),
        "language": "zh",
        "ui_language": "zh-CN",
        "whisper_cli": "whisper-cli",
        "ffmpeg": "ffmpeg",
        "scan_interval_seconds": 10,
        "stable_window_seconds": 5,
        "retry_backoff_seconds": 5,
        "auto_transcribe": True,
        "threads": 4,
        "transcription_provider": "minimax" if platform_support.is_windows() else "local",
        "minimax_api_key_file": "",
        "stt_hub_api_key_file": "",
        "minimax_model": "asr-1.0",
        "minimax_endpoint": "https://api.minimaxi.com/v1/speech_to_text",
        "minimax_endpoint_profile": "minimax",
        "minimax_chunk_seconds": 240,
        "minimax_chunking": "silence",
        "minimax_overlap_seconds": 8,
        "minimax_silence_threshold_db": -35,
        "minimax_silence_duration": 0.45,
        "stt_hub_chunk_seconds": 120,
        "stt_hub_chunking": "silence",
        "stt_hub_overlap_seconds": 2,
        "stt_hub_silence_threshold_db": -35,
        "stt_hub_silence_duration": 0.45,
        "output_formats": ["markdown", "txt", "srt"],
        "include_timestamps": True,
        "include_speakers": True,
        "title_enabled": False,
        "title_provider": "deepseek",
        "title_model": "deepseek-flash",
        "update_channel": "stable",
    }
    with target.open("w", encoding="utf-8") as handle:
        json.dump(example, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    return target

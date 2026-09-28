"""Small platform boundaries used by the desktop application.

The core import/transcription code is deliberately platform-neutral.  This
module keeps the handful of operating-system decisions in one place so a
Windows build can use normal user folders without changing existing macOS
installations.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Final


# These are the user-facing provider ids.  The Python transcription adapter
# still uses ``minimax`` with an endpoint profile for backwards compatibility,
# but Windows must never surface the local provider or its model settings.
WINDOWS_PROVIDER_IDS: Final[tuple[str, ...]] = ("minimax", "stt-hub")
MACOS_PROVIDER_IDS: Final[tuple[str, ...]] = ("local", "minimax", "stt-hub")


def is_windows() -> bool:
    return os.name == "nt" or sys.platform.startswith("win")


def is_macos() -> bool:
    return sys.platform == "darwin"


def platform_name() -> str:
    if is_windows():
        return "windows"
    if is_macos():
        return "macos"
    return sys.platform


def default_provider() -> str:
    """Return the provider selected on a fresh install for this platform."""
    return "minimax" if is_windows() else "local"


def provider_ids() -> tuple[str, ...]:
    """Return providers that may be presented by the current desktop build."""
    return WINDOWS_PROVIDER_IDS if is_windows() else MACOS_PROVIDER_IDS


def supports_local_transcription() -> bool:
    """Whether this build may expose the legacy local Whisper provider."""
    return not is_windows()


def default_app_data_dir() -> Path:
    """Return the per-user, non-roaming PlugScribe data directory."""
    if is_windows():
        root = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(root) / "PlugScribe"
    if is_macos():
        return Path.home() / "Library" / "Application Support" / "PlugScribe"
    return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / "PlugScribe"


def default_library_dir() -> Path:
    """Return the default durable recording library directory."""
    if is_windows():
        root = os.environ.get("USERPROFILE") or str(Path.home())
        return Path(root) / "Documents" / "PlugScribe"
    return Path.home() / "Documents" / "PlugScribe"


def default_source_dir() -> Path:
    """Return a safe default inbox outside the durable recording library."""
    if is_windows():
        root = os.environ.get("USERPROFILE") or str(Path.home())
        return Path(root) / "Documents" / "PlugScribe-Import"
    return Path.home() / "Music" / "PlugScribe-inbox"


def default_model_path() -> Path:
    """Return the legacy local-model location.

    Windows beta.3 never exposes or uses this path, but retaining a stable
    value makes old config serialization and macOS behavior deterministic.
    """
    if is_windows():
        return default_app_data_dir() / "Models" / "ggml-base.bin"
    return Path.home() / "Models" / "ggml-base.bin"


def default_config_path() -> Path:
    return default_app_data_dir() / "config.json"


def supported_transcription_provider(provider: str) -> bool:
    """Whether a provider is allowed in the current desktop build."""
    normalized = str(provider).strip().lower()
    return normalized in provider_ids()


def describe() -> dict[str, object]:
    """A non-sensitive platform DTO for the UI and release diagnostics."""
    return {
        "name": platform_name(),
        "windows": is_windows(),
        "macos": is_macos(),
        "windows_remote_only": is_windows(),
        "provider_ids": list(provider_ids()),
        "default_provider": default_provider(),
        "supports_local_transcription": supports_local_transcription(),
        "app_data_dir": str(default_app_data_dir()),
        "library_dir": str(default_library_dir()),
    }


# A named API is useful to the HTTP/UI layer and makes the platform contract
# easy to test without importing any desktop toolkit.
def platform_info() -> dict[str, object]:
    return describe()


def get_platform_info() -> dict[str, object]:
    return describe()

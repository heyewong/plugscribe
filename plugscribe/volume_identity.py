"""Stable, read-only identity for mounted volumes.

Mount paths and volume labels are not identities: the same path can be reused
by a different disk after an eject.  Authorization is therefore keyed by the
Windows volume serial number or the macOS volume UUID.
"""
from __future__ import annotations

import os
import plistlib
import subprocess
import sys
import time
from pathlib import Path, PurePath
from typing import Any, Callable

from .device import volume_root_for
from .windows_volumes import DRIVE_REMOVABLE, WinVolumeAPI

_MACOS_UUID_TTL_SECONDS = 30.0
_macos_uuid_cache: dict[str, tuple[float, int, str | None]] = {}


def windows_volume_identity(root: PurePath | str, *, api: Any | None = None) -> str | None:
    """Return the Windows volume serial as a stable identity string."""
    api = api or WinVolumeAPI()
    try:
        serial = api.GetVolumeInformationW(str(root))
    except (AttributeError, OSError, TypeError):
        return None
    if not serial:
        return None
    return f"windows-volume-serial:{int(serial):08x}"


def _macos_volume_uuid(
    root: Path,
    *,
    runner: Callable[..., subprocess.CompletedProcess] | None = None,
) -> str | None:
    try:
        result = (runner or subprocess.run)(
            ["diskutil", "info", "-plist", str(root)],
            capture_output=True,
            check=False,
            timeout=5,
        )
        if result.returncode != 0 or not result.stdout:
            return None
        payload = plistlib.loads(result.stdout)
    except (OSError, subprocess.TimeoutExpired, plistlib.InvalidFileException, ValueError):
        return None
    value = payload.get("VolumeUUID") if isinstance(payload, dict) else None
    text = str(value).strip() if value else ""
    return f"macos-volume-uuid:{text}" if text else None


def _cached_macos_uuid(root: Path) -> str | None:
    try:
        device = os.stat(root).st_dev
    except OSError:
        return _macos_volume_uuid(root)
    key = str(root)
    now = time.monotonic()
    cached = _macos_uuid_cache.get(key)
    if cached is not None and cached[0] > now and cached[1] == device:
        return cached[2]
    identity = _macos_volume_uuid(root)
    _macos_uuid_cache[key] = (now + _MACOS_UUID_TTL_SECONDS, device, identity)
    return identity


def volume_identity(path: PurePath | str, *, platform: str | None = None) -> str | None:
    """Return a stable hardware-backed identity for the volume containing *path*."""
    platform = platform or sys.platform
    root = volume_root_for(path, platform=platform)
    if platform.startswith("win"):
        return windows_volume_identity(root)
    if platform == "darwin":
        return _cached_macos_uuid(Path(root))
    return None


def volume_is_removable(path: PurePath | str, *, platform: str | None = None,
                        api: Any | None = None) -> bool:
    """Return whether *path* lives on a removable volume."""
    platform = platform or sys.platform
    root = volume_root_for(path, platform=platform)
    if platform.startswith("win"):
        api = api or WinVolumeAPI()
        try:
            return int(api.GetDriveTypeW(str(root))) == DRIVE_REMOVABLE
        except (AttributeError, OSError, TypeError):
            return False
    if platform == "darwin":
        parts = Path(root).parts
        return len(parts) >= 3 and parts[0] == "/" and parts[1] == "Volumes"
    return False

"""Read-only identification of mounted recorder sources."""

from __future__ import annotations

import ctypes
import json
import re
import subprocess
import sys
import time
from pathlib import Path, PurePath, PureWindowsPath
from typing import Any, Callable
from xml.etree import ElementTree

# A mounted volume keeps its model for as long as it stays attached, so a short
# cache stops the two-second scanner and the three-second status page from
# launching a fresh PowerShell process on every poll.
_DISK_MODEL_TTL_SECONDS = 60.0
_disk_model_cache: dict[str, tuple[float, str | None]] = {}
_GENERIC_DISK_MODEL = re.compile(r"(microsoft\s+(virtual|虚拟)\s*disk|virtual\s+disk|虚拟磁盘)", re.IGNORECASE)

# The desktop shell and the pipeline both run without a console of their own, so
# every console child would otherwise open its own window.
_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def volume_root_for(source_dir: PurePath | str, *, platform: str | None = None) -> PurePath:
    platform = platform or sys.platform
    if platform.startswith("win"):
        path = PureWindowsPath(source_dir)
        return PureWindowsPath(path.drive + "\\") if path.drive else path
    path = Path(source_dir)
    if len(path.parts) >= 3 and path.parts[0] == "/" and path.parts[1] == "Volumes":
        return Path("/Volumes") / path.parts[2]
    return path


def _windows_volume_name(root: PurePath) -> str | None:
    try:
        label = ctypes.create_unicode_buffer(261)
        serial, maximum, flags = (ctypes.c_ulong() for _ in range(3))
        ok = ctypes.windll.kernel32.GetVolumeInformationW(str(root), label, len(label), ctypes.byref(serial), ctypes.byref(maximum), ctypes.byref(flags), None, 0)
        return label.value or None if ok else None
    except (AttributeError, OSError):
        return None


def volume_name(source_dir: PurePath | str, *, platform: str | None = None, resolver: Callable[[PurePath], str | None] | None = None) -> str | None:
    platform = platform or sys.platform
    root = volume_root_for(source_dir, platform=platform)
    if resolver:
        return resolver(root)
    if platform.startswith("win"):
        return _windows_volume_name(root) or (str(root).rstrip("\\/") or None)
    return root.name


def _read_capability(capability_path: Path) -> tuple[str | None, str | None]:
    model = manufacturer = None
    try:
        if capability_path.is_file():
            for element in ElementTree.parse(capability_path).getroot().iter():
                tag = element.tag.rsplit("}", 1)[-1]
                if tag == "Model" and element.text:
                    model = element.text.strip()
                elif tag == "Manufacturer" and element.text:
                    manufacturer = element.text.strip()
    except (OSError, ElementTree.ParseError):
        pass
    return model, manufacturer


def _query_windows_disk_model(drive: str) -> str | None:
    script = (
        f"$drive='{drive}';"
        "$logical=Get-CimInstance Win32_LogicalDisk -Filter \"DeviceID='$drive'\";"
        "$partition=Get-CimAssociatedInstance -InputObject $logical -Association Win32_LogicalDiskToPartition | Select-Object -First 1;"
        "$disk=if($partition){Get-CimAssociatedInstance -InputObject $partition -Association Win32_DiskDriveToDiskPartition | Select-Object -First 1};"
        "if($disk){[pscustomobject]@{model=$disk.Model;drive_type=$logical.DriveType}|ConvertTo-Json -Compress}"
    )
    try:
        result = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
            creationflags=_CREATE_NO_WINDOW,
        )
        payload = json.loads(result.stdout) if result.returncode == 0 and result.stdout.strip() else {}
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return None
    if not isinstance(payload, dict) or str(payload.get("drive_type")) != "2":
        return None
    model = payload.get("model")
    text = str(model).strip() if model else ""
    return text if text and not _GENERIC_DISK_MODEL.search(text) else None


def _windows_disk_model(root: PurePath, *, ttl: float = _DISK_MODEL_TTL_SECONDS) -> str | None:
    """Return the read-only USB disk model associated with a Windows volume."""
    drive = PureWindowsPath(root).drive
    if not re.fullmatch(r"[A-Za-z]:", drive or ""):
        return None
    now = time.monotonic()
    cached = _disk_model_cache.get(drive)
    if cached is not None and ttl > 0 and now - cached[0] < ttl:
        return cached[1]
    model = _query_windows_disk_model(drive)
    _disk_model_cache[drive] = (now, model)
    return model


def _capability_paths(root: PurePath, *, platform: str) -> tuple[Path, ...]:
    root_path = Path(root)
    if platform.startswith("win"):
        # Sony stores this metadata beside REC_FILE rather than necessarily at
        # the volume root. These are known locations; never walk removable media.
        return (root_path / "capability_02.xml", root_path / "PRIVATE" / "SONY" / "capability_02.xml")
    return (root_path / "capability_02.xml",)
def device_info(source_dir: Path, *, platform: str | None = None, resolver: Callable[[PurePath], str | None] | None = None) -> dict[str, Any]:
    platform = platform or sys.platform
    root = volume_root_for(source_dir, platform=platform)
    name = volume_name(source_dir, platform=platform, resolver=resolver)
    connected = Path(source_dir).is_dir()
    capability_paths = _capability_paths(root, platform=platform)
    capability_path = next((path for path in capability_paths if path.is_file()), capability_paths[0])
    model, manufacturer = _read_capability(capability_path)
    if platform.startswith("win") and connected and not model:
        model = _windows_disk_model(root)
    return {
        "connected": connected,
        "status": "已连接" if connected else "等待设备",
        "model": model or None,
        "manufacturer": manufacturer,
        "volume": name,
        "volume_path": str(root),
        "source_dir": str(source_dir),
        "capability_path": str(capability_path),
    }

"""Read-only identification of mounted recorder sources."""

from __future__ import annotations

import ctypes
import sys
from pathlib import Path, PurePath, PureWindowsPath
from typing import Any, Callable
from xml.etree import ElementTree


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


def device_info(source_dir: Path, *, platform: str | None = None, resolver: Callable[[PurePath], str | None] | None = None) -> dict[str, Any]:
    platform = platform or sys.platform
    root = volume_root_for(source_dir, platform=platform)
    name = volume_name(source_dir, platform=platform, resolver=resolver)
    capability_path = root / "capability_02.xml"
    model, manufacturer = _read_capability(Path(capability_path))
    connected = Path(source_dir).is_dir()
    return {
        "connected": connected,
        "status": "已连接" if connected else "等待设备",
        "model": model or ("未知设备" if connected else None),
        "manufacturer": manufacturer,
        "volume": name,
        "volume_path": str(root),
        "source_dir": str(source_dir),
        "capability_path": str(capability_path),
    }

"""Read-only identification of mounted recorder sources."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from xml.etree import ElementTree


def device_info(source_dir: Path) -> dict[str, Any]:
    parts = source_dir.parts
    volume_name = parts[2] if len(parts) > 2 and parts[1] == "Volumes" else None
    volume_path = Path("/Volumes") / volume_name if volume_name else None
    capability_path = volume_path / "capability_02.xml" if volume_path else None
    model = manufacturer = None
    if capability_path and capability_path.is_file():
        try:
            root = ElementTree.parse(capability_path).getroot()
            for element in root.iter():
                tag = element.tag.rsplit("}", 1)[-1]
                if tag == "Model" and element.text:
                    model = element.text.strip()
                elif tag == "Manufacturer" and element.text:
                    manufacturer = element.text.strip()
        except (OSError, ElementTree.ParseError):
            pass
    connected = source_dir.is_dir()
    return {
        "connected": connected, "status": "已连接" if connected else "等待设备",
        "model": model or ("未知设备" if connected else None), "manufacturer": manufacturer,
        "volume": volume_name, "volume_path": str(volume_path) if volume_path else None,
        "source_dir": str(source_dir), "capability_path": str(capability_path) if capability_path else None,
    }

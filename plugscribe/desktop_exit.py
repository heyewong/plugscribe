"""Intent marker that tells a native shell why the backend stopped.

The macOS launcher and the Windows shell own the meaning of a backend exit: a
user-requested quit ends the whole app, an in-place update hands over to the
swap helper, and anything else is a crash the shell retries.  The backend cannot
signal that directly, so an explicit exit leaves a small marker next to the app
data and the shell reads it after the backend has stopped.

The marker is cleared whenever a backend starts, so a leftover file can never
turn a later crash into a quit.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from .util import atomic_write_json

MARKER_NAME = "user-exit.json"


def marker_path(app_data_dir: Path) -> Path:
    return Path(app_data_dir) / MARKER_NAME


def write_marker(app_data_dir: Path, *, pid: int | None = None) -> Path:
    marker = marker_path(app_data_dir)
    atomic_write_json(marker, {"pid": pid, "created_at": time.time()})
    return marker


def read_marker(app_data_dir: Path) -> dict[str, Any] | None:
    try:
        value = json.loads(marker_path(app_data_dir).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return value if isinstance(value, dict) else None


def clear_marker(app_data_dir: Path) -> None:
    marker_path(app_data_dir).unlink(missing_ok=True)

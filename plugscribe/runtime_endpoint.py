"""Small, non-database record of the live loopback API endpoint.

Native shells may choose a random local port (the Windows shell does).  The
stdio MCP server cannot ask the shell for that port, so the running AppService
publishes it in the user's PlugScribe data directory.  This file contains no
recording content or credentials; it only identifies the local loopback URL
and the library that is served there.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from .util import atomic_write_json, now_iso


RUNTIME_ENDPOINT_FILE = "runtime-endpoint.json"


def endpoint_path(app_data_dir: Path) -> Path:
    return Path(app_data_dir) / RUNTIME_ENDPOINT_FILE


def publish(app_data_dir: Path, *, api_base_url: str, library_id: str | None) -> None:
    atomic_write_json(endpoint_path(app_data_dir), {
        "api_base_url": str(api_base_url).rstrip("/"),
        "library_id": library_id,
        "pid": os.getpid(),
        "updated_at": now_iso(),
    })


def read(app_data_dir: Path) -> dict[str, Any] | None:
    try:
        value = json.loads(endpoint_path(app_data_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return None
    if not isinstance(value, dict):
        return None
    if not isinstance(value.get("api_base_url"), str) or not value["api_base_url"].strip():
        return None
    return value


def clear(app_data_dir: Path, *, pid: int | None = None) -> None:
    """Remove the record without deleting a newer owner's endpoint."""
    path = endpoint_path(app_data_dir)
    try:
        current = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return
    except (OSError, ValueError, UnicodeDecodeError):
        current = None
    if isinstance(current, dict) and pid is not None and current.get("pid") != pid:
        return
    try:
        path.unlink()
    except FileNotFoundError:
        pass

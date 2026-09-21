"""Private credential storage for PlugScribe providers.

The development file helper is intentionally opt-in through the
``PLUGSCRIBE_DEEPSEEK_API_KEY_FILE`` environment variable.  There is no
integration with pi or any other agent's configuration.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Protocol


class CredentialStore(Protocol):
    def get(self, name: str) -> str | None: ...
    def set(self, name: str, value: str) -> None: ...
    def delete(self, name: str) -> None: ...


class KeychainCredentialStore:
    """macOS Keychain backend using PlugScribe's own service namespace."""

    service = "com.plugscribe.credentials"

    def __init__(self, *, service: str | None = None, runner=subprocess.run):
        self.service = service or self.service
        self._runner = runner

    def get(self, name: str) -> str | None:
        result = self._runner(
            ["security", "find-generic-password", "-s", self.service, "-a", name, "-w"],
            capture_output=True, text=True, check=False,
        )
        if result.returncode != 0:
            return None
        value = (result.stdout or "").strip()
        return value or None

    def set(self, name: str, value: str) -> None:
        if not value or "\x00" in value:
            raise ValueError("凭据不能为空")
        result = self._runner(
            ["security", "add-generic-password", "-U", "-s", self.service, "-a", name, "-w", value],
            capture_output=True, text=True, check=False,
        )
        if result.returncode != 0:
            raise OSError("无法保存 PlugScribe 凭据")

    def delete(self, name: str) -> None:
        self._runner(
            ["security", "delete-generic-password", "-s", self.service, "-a", name],
            capture_output=True, text=True, check=False,
        )


class MemoryCredentialStore:
    """Small injectable store for unit tests; never used by production code."""

    def __init__(self, initial: dict[str, str] | None = None):
        self.values = dict(initial or {})

    def get(self, name: str) -> str | None:
        return self.values.get(name)

    def set(self, name: str, value: str) -> None:
        self.values[name] = value

    def delete(self, name: str) -> None:
        self.values.pop(name, None)


class DevelopmentFileCredentialStore:
    """Read-only development key file with strict ownership/mode checks."""

    def __init__(self, path: str | Path):
        self.path = Path(path).expanduser()

    def get(self, name: str = "deepseek") -> str | None:
        del name
        stat = self.path.stat()
        if stat.st_uid != os.getuid() or stat.st_mode & 0o077:
            raise PermissionError("研发凭据文件必须由当前用户拥有且权限不宽于 0600")
        value = self.path.read_text(encoding="utf-8").strip()
        if not value:
            raise ValueError("研发凭据文件为空")
        return value

    def set(self, name: str, value: str) -> None:  # pragma: no cover - safety guard
        raise PermissionError("研发凭据文件是只读入口")

    def delete(self, name: str) -> None:  # pragma: no cover - safety guard
        raise PermissionError("研发凭据文件是只读入口")


def development_credential_store() -> DevelopmentFileCredentialStore | None:
    path = os.environ.get("PLUGSCRIBE_DEEPSEEK_API_KEY_FILE")
    return DevelopmentFileCredentialStore(path) if path else None

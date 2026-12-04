"""Private credential storage for PlugScribe providers.

The development file helper is intentionally opt-in through the
``PLUGSCRIBE_DEEPSEEK_API_KEY_FILE`` environment variable.  There is no
integration with pi or any other agent's configuration.
"""

from __future__ import annotations

import os
import ctypes
from ctypes import wintypes
import subprocess
from pathlib import Path
from typing import Protocol

from . import platform_support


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
        if os.name == "nt":
            raise PermissionError("研发凭据文件只支持 POSIX 权限检查；Windows 请使用 Credential Manager")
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


class _CREDENTIALW(ctypes.Structure):
    _fields_ = [
        ("Flags", wintypes.DWORD), ("Type", wintypes.DWORD),
        ("TargetName", wintypes.LPWSTR), ("Comment", wintypes.LPWSTR),
        ("LastWritten", wintypes.FILETIME), ("CredentialBlobSize", wintypes.DWORD),
        ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
        ("Persist", wintypes.DWORD), ("AttributeCount", wintypes.DWORD),
        ("Attributes", ctypes.c_void_p), ("TargetAlias", wintypes.LPWSTR),
        ("UserName", wintypes.LPWSTR),
    ]


class WindowsCredentialStore:
    """Windows Credential Manager backend in PlugScribe's namespace."""

    service = "com.plugscribe.credentials"
    CRED_TYPE_GENERIC = 1
    CRED_PERSIST_LOCAL_MACHINE = 2
    ERROR_NOT_FOUND = 1168
    MAX_CREDENTIAL_BLOB_SIZE = 2560

    def __init__(self, *, api=None):
        if os.name != "nt":
            raise OSError("WindowsCredentialStore 仅支持 Windows")
        if api is None:
            api = ctypes.WinDLL("advapi32", use_last_error=True)
        self._api = api
        self._read = api.CredReadW
        self._write = api.CredWriteW
        self._delete = api.CredDeleteW
        self._free = api.CredFree
        # ctypes functions expose these attributes; fakes used in tests need not.
        for fn, restype, argtypes in (
            (self._read, wintypes.BOOL, [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(ctypes.POINTER(_CREDENTIALW))]),
            (self._write, wintypes.BOOL, [ctypes.POINTER(_CREDENTIALW), wintypes.DWORD]),
            (self._delete, wintypes.BOOL, [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]),
            (self._free, None, [ctypes.c_void_p]),
        ):
            try:
                fn.restype, fn.argtypes = restype, argtypes
            except AttributeError:
                pass

    @classmethod
    def _target(cls, name: str) -> str:
        return f"{cls.service}/{name}"

    def get(self, name: str) -> str | None:
        pointer = ctypes.POINTER(_CREDENTIALW)()
        if not self._read(self._target(name), self.CRED_TYPE_GENERIC, 0, ctypes.byref(pointer)):
            return None
        try:
            record = pointer.contents
            if not record.CredentialBlobSize or not record.CredentialBlob:
                return None
            raw = ctypes.string_at(record.CredentialBlob, record.CredentialBlobSize)
            return raw.decode("utf-16-le") or None
        finally:
            self._free(pointer)

    def set(self, name: str, value: str) -> None:
        if not value or "\x00" in value:
            raise ValueError("凭据不能为空")
        raw = value.encode("utf-16-le")
        if len(raw) > self.MAX_CREDENTIAL_BLOB_SIZE:
            raise ValueError("凭据超过 Windows Credential Manager 的 2560 字节限制")
        blob = (ctypes.c_ubyte * len(raw)).from_buffer_copy(raw)
        record = _CREDENTIALW(Type=self.CRED_TYPE_GENERIC,
                               TargetName=self._target(name),
                               CredentialBlobSize=len(raw), CredentialBlob=blob,
                               Persist=self.CRED_PERSIST_LOCAL_MACHINE,
                               UserName="PlugScribe")
        if not self._write(ctypes.byref(record), 0):
            raise OSError("无法保存 PlugScribe 凭据")

    def delete(self, name: str) -> None:
        self._delete(self._target(name), self.CRED_TYPE_GENERIC, 0)


def default_credential_store() -> CredentialStore:
    return WindowsCredentialStore() if platform_support.is_windows() else KeychainCredentialStore()

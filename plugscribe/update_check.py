"""Read the self-hosted PlugScribe beta manifest to see whether a newer build exists.

This is a convenience check, never a gate: it does not validate a licence, does
not require an account, and never blocks the application. When the network or
the manifest is unavailable the app keeps working with the current version.

The manifest is the public contract served at
``https://release.0ma.ai/plugscribe/beta/latest.json`` (see
``docs/product/UPDATE_MANIFEST.md``).
"""

from __future__ import annotations

import json
import platform
import re
import sys
import threading
import time
from datetime import datetime, timezone
from typing import Any, Callable, Mapping
from urllib.request import Request, urlopen

from .update_signing import verify_manifest


MANIFEST_URL = "https://release.0ma.ai/plugscribe/beta/latest.json"
DEFAULT_TTL_SECONDS = 6 * 60 * 60
DEFAULT_TIMEOUT_SECONDS = 5.0
VERSION_RE = re.compile(r"^(?P<major>\d+)\.(?P<minor>\d+)\.(?P<patch>\d+)(?:-(?P<stage>[A-Za-z]+)\.(?P<number>\d+))?$")


def parse_version(value: str) -> tuple[int, int, int, int, int] | None:
    match = VERSION_RE.fullmatch(str(value).strip())
    if not match:
        return None
    stage = match.group("stage")
    return (
        int(match.group("major")),
        int(match.group("minor")),
        int(match.group("patch")),
        0 if stage else 1,
        int(match.group("number")) if stage else 0,
    )


def compare_versions(left: str, right: str) -> int | None:
    parsed_left, parsed_right = parse_version(left), parse_version(right)
    if parsed_left is None or parsed_right is None:
        return None
    if parsed_left == parsed_right:
        return 0
    return 1 if parsed_left > parsed_right else -1


def platform_key() -> str | None:
    if sys.platform == "darwin":
        machine = platform.machine().lower()
        return "darwin-arm64" if machine in {"arm64", "aarch64"} else "darwin-x86_64"
    if sys.platform == "win32":
        return "windows-x64"
    return None


def fetch_manifest(url: str = MANIFEST_URL, *, timeout: float = DEFAULT_TIMEOUT_SECONDS,
                   opener: Callable[..., Any] = urlopen) -> dict[str, Any]:
    request = Request(url, headers={"Accept": "application/json", "User-Agent": "PlugScribe-update-check"})
    with opener(request, timeout=timeout) as response:
        payload = response.read()
    value = json.loads(payload)
    if not isinstance(value, dict):
        raise ValueError("update manifest is not an object")
    return value


class UpdateChecker:
    """Cached, non-blocking update lookup."""

    def __init__(
        self,
        current_version: Callable[[], str],
        *,
        url: str = MANIFEST_URL,
        ttl: float = DEFAULT_TTL_SECONDS,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
        opener: Callable[..., Any] = urlopen,
        clock: Callable[[], float] = time.time,
        platform_key: Callable[[], str | None] = platform_key,
        public_keys: Mapping[Any, bytes] | None = None,
    ):
        self.current_version = current_version
        self.url = url
        self.ttl = ttl
        self.timeout = timeout
        self.opener = opener
        self.clock = clock
        self.platform_key = platform_key
        self.public_keys = public_keys
        self._lock = threading.Lock()
        self._result: dict[str, Any] | None = None
        self._checked_at = 0.0
        self._refreshing = False

    def status(self, *, force: bool = False) -> dict[str, Any]:
        if force:
            self._refresh()
        else:
            self._refresh_in_background_when_stale()
        with self._lock:
            return dict(self._result) if self._result else {"state": "unknown"}

    def _stale(self, now: float) -> bool:
        return self._result is None or (now - self._checked_at) >= self.ttl

    def _refresh_in_background_when_stale(self) -> None:
        with self._lock:
            if self._refreshing or not self._stale(self.clock()):
                return
            self._refreshing = True
        threading.Thread(target=self._background_refresh, name="plugscribe-update-check", daemon=True).start()

    def _background_refresh(self) -> None:
        try:
            self._refresh()
        finally:
            with self._lock:
                self._refreshing = False

    def _refresh(self) -> None:
        result = self._evaluate()
        with self._lock:
            self._result = result
            self._checked_at = self.clock()

    def _evaluate(self) -> dict[str, Any]:
        current = str(self.current_version())
        evaluated_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        base = {"current": current, "checked_at": evaluated_at}
        key = self.platform_key()
        if key is None:
            return {**base, "state": "unsupported", "message": "当前平台不在公开更新通道"}
        try:
            manifest = fetch_manifest(self.url, timeout=self.timeout, opener=self.opener)
        except Exception:  # noqa: BLE001 - any network/parse failure is non-fatal
            return {**base, "state": "unavailable", "message": "暂时无法获取更新信息"}
        if manifest.get("schema") != 1 or manifest.get("product") != "plugscribe":
            return {**base, "state": "unavailable", "message": "更新信息格式无法识别"}
        signature_state = verify_manifest(manifest, self.public_keys)
        if signature_state == "invalid":
            return {**base, "state": "unavailable", "signature": "invalid", "message": "更新信息签名校验失败"}
        latest = str(manifest.get("release") or "")
        desktop = manifest.get("desktop")
        entry = desktop.get(key) if isinstance(desktop, dict) else None
        if not isinstance(entry, dict):
            return {**base, "state": "unavailable", "message": "更新信息未包含当前平台"}
        comparison = compare_versions(latest, current)
        if comparison is None:
            return {**base, "state": "unavailable", "message": "版本号无法比较"}
        announcement = manifest.get("announcement")
        if not isinstance(announcement, dict):
            announcement = None
        elif comparison <= 0 and announcement.get("level") not in {"warning", "critical"}:
            # Release announcements describe the update itself. Repeating an
            # informational one after the user already installed that release
            # looks like a fresh notification. Warnings still reach every
            # client so service or security notices are not tied to an update.
            announcement = None
        result = {
            **base,
            "state": "available" if comparison > 0 else "up_to_date",
            "latest": latest,
            "filename": entry.get("filename"),
            "download_url": entry.get("url"),
            "sha256": entry.get("sha256"),
            "size": entry.get("size"),
            "published_at": manifest.get("published_at"),
            "signature": signature_state,
            "announcement": announcement,
        }
        return result

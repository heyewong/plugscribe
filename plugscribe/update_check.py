"""Read the self-hosted PlugScribe release manifests to find a newer build.

The public contract is one mutable manifest per channel under
``https://release.0ma.ai/meta/plugscribe/<channel>/desktop/latest.json``. The
legacy ``/plugscribe/<channel>/latest.json`` paths remain available for older
clients through the edge adapter. A client on a channel may also install
releases from any more stable channel, so a beta client promotes itself to a
newer stable release without a separate build. The manifest, not the client,
carries the download URL, size, and SHA-256.
"""

from __future__ import annotations

import json
import platform
import sys
import threading
import time
from datetime import datetime, timezone
from typing import Any, Callable, Mapping
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from . import channels, versioning
from .update_signing import verify_manifest


MANIFEST_BASE_URL = "https://release.0ma.ai/meta/plugscribe"
MANIFEST_URL = f"{MANIFEST_BASE_URL}/beta/desktop/latest.json"
DEFAULT_TTL_SECONDS = 6 * 60 * 60
DEFAULT_TIMEOUT_SECONDS = 5.0


def parse_version(value: str) -> versioning.Version | None:
    return versioning.parse(value)


def compare_versions(left: str, right: str) -> int | None:
    return versioning.compare(left, right)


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
    """Cached, non-blocking update lookup across a channel chain."""

    def __init__(
        self,
        current_version: Callable[[], str],
        *,
        url: str | None = None,
        channel_provider: Callable[[], str] | None = None,
        base_url: str = MANIFEST_BASE_URL,
        ttl: float = DEFAULT_TTL_SECONDS,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
        opener: Callable[..., Any] = urlopen,
        clock: Callable[[], float] = time.time,
        platform_key: Callable[[], str | None] = platform_key,
        public_keys: Mapping[Any, bytes] | None = None,
    ):
        self.current_version = current_version
        # ``url`` is a single-feed override used by tests and diagnostics.
        # Normal operation derives one URL per channel from ``base_url``.
        self.url = url
        self.channel_provider = channel_provider or (lambda: "beta")
        self.base_url = base_url.rstrip("/")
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

    def _channel(self) -> str:
        try:
            return channels.validate(self.channel_provider())
        except Exception:  # noqa: BLE001 - a broken config must not break updates
            return channels.DEFAULT_CHANNEL

    def _feeds(self, channel: str) -> tuple[tuple[str, str], ...]:
        if self.url:
            return ((channel, self.url),)
        return tuple(
            (name, f"{self.base_url}/{name}/desktop/latest.json")
            for name in channels.candidates(channel)
        )

    def _stale(self, now: float) -> bool:
        return (
            self._result is None
            or self._result.get("channel") != self._channel()
            or (now - self._checked_at) >= self.ttl
        )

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
        channel = self._channel()
        evaluated_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        base = {"current": current, "checked_at": evaluated_at, "channel": channel}
        key = self.platform_key()
        if key is None:
            return {**base, "state": "unsupported", "message": "当前平台不在公开更新通道"}

        candidates: list[dict[str, Any]] = []
        invalid_signature = False
        feeds = self._feeds(channel)
        missing_feeds = 0
        for feed, url in feeds:
            try:
                manifest = fetch_manifest(url, timeout=self.timeout, opener=self.opener)
            except HTTPError as error:
                if error.code == 404:
                    missing_feeds += 1
                continue
            except Exception:  # noqa: BLE001 - any network/parse failure is non-fatal
                continue
            if manifest.get("schema") != 1 or manifest.get("product") != "plugscribe":
                continue
            # A feed may only advertise its own channel. This prevents a
            # stable client from accepting a beta manifest placed at the
            # stable URL (and vice versa).
            if manifest.get("channel") != feed:
                continue
            signature_state = verify_manifest(manifest, self.public_keys)
            if signature_state == "invalid":
                invalid_signature = True
                continue
            latest = str(manifest.get("release") or "")
            desktop = manifest.get("desktop")
            entry = desktop.get(key) if isinstance(desktop, dict) else None
            if not isinstance(entry, dict):
                continue
            if compare_versions(latest, current) is None:
                continue
            candidates.append({
                "feed": feed,
                "latest": latest,
                "filename": entry.get("filename"),
                "download_url": entry.get("url"),
                "sha256": entry.get("sha256"),
                "size": entry.get("size"),
                "published_at": manifest.get("published_at"),
                "signature": signature_state,
                "announcement": manifest.get("announcement"),
            })

        if not candidates:
            result = {**base, "state": "unavailable", "message": "暂时无法获取更新信息"}
            if invalid_signature:
                result["signature"] = "invalid"
                result["message"] = "更新信息签名校验失败"
            elif missing_feeds == len(feeds):
                result = {
                    **base,
                    "state": "up_to_date",
                    "message": "当前已是最新版本（稳定版尚未发布）" if channel == "stable"
                    else "当前已是最新版本（所选通道暂无已发布版本）",
                }
            return result

        # Feeds are already ordered from most to least stable. A later
        # candidate only wins on a strictly higher SemVer precedence, so an
        # equal version never replaces stable with beta.
        best = candidates[0]
        for candidate in candidates[1:]:
            comparison = compare_versions(candidate["latest"], best["latest"])
            if comparison is not None and comparison > 0:
                best = candidate

        comparison = compare_versions(best["latest"], current)
        announcement = best.get("announcement")
        if not isinstance(announcement, dict):
            announcement = None
        elif comparison <= 0 and announcement.get("level") not in {"warning", "critical"}:
            # Release announcements describe the update itself. Repeating an
            # informational one after the user already installed that release
            # looks like a fresh notification. Warnings still reach every
            # client so service or security notices are not tied to an update.
            announcement = None
        return {
            **base,
            "state": "available" if comparison > 0 else "up_to_date",
            "feed": best["feed"],
            "latest": best["latest"],
            "filename": best["filename"],
            "download_url": best["download_url"],
            "sha256": best["sha256"],
            "size": best["size"],
            "published_at": best["published_at"],
            "signature": best["signature"],
            "announcement": announcement,
        }

"""Optional, failure-isolated local event-hook delivery.

The core only emits a thin reference payload.  It never reads transcripts for
delivery and never imports a consumer; adapters live outside the application
package and fetch the read-only API themselves.
"""

from __future__ import annotations

import ipaddress
import json
import logging
import queue
import subprocess
import threading
import time
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable
from urllib.parse import urlsplit

from .config import EventHookConfig
from .references import format_recording_permalink, format_recording_ref


EVENT_TRANSCRIPTION_COMPLETED = "transcription.completed"
DEFAULT_API_BASE_URL = "http://127.0.0.1:8765"

_LOGGER = logging.getLogger("plugscribe.event_hook")


class EventHookValidationError(ValueError):
    """The configured webhook URL is not safe to call."""


def _is_loopback_host(host: str) -> bool:
    normalized = host.rstrip(".").lower()
    if normalized == "localhost":
        return True
    try:
        return ipaddress.ip_address(normalized).is_loopback
    except ValueError:
        return False


def validate_webhook_url(url: str, *, allow_remote: bool = False) -> str:
    """Validate a webhook target and enforce the plaintext-HTTP boundary."""
    if not isinstance(url, str) or not url.strip():
        raise EventHookValidationError("webhook_url 为空")
    try:
        parsed = urlsplit(url.strip())
        _ = parsed.port
    except ValueError as error:
        raise EventHookValidationError(f"webhook_url 无效：{error}") from error
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise EventHookValidationError("webhook_url 必须是 http(s) URL")
    if parsed.username or parsed.password:
        raise EventHookValidationError("webhook_url 不能包含用户信息")
    if parsed.scheme == "http" and not _is_loopback_host(parsed.hostname) and not allow_remote:
        raise EventHookValidationError(
            "明文 HTTP Webhook 只允许本机回环地址；远端请使用 HTTPS 或显式 allow_remote_webhook=true"
        )
    return url.strip()


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _api_base_url_text(value: str) -> str:
    text = str(value or "").strip().rstrip("/")
    if not text:
        return DEFAULT_API_BASE_URL
    parsed = urlsplit(text)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return DEFAULT_API_BASE_URL
    return text


def build_transcription_completed_payload(
    *,
    library_id: str,
    recording_key: str,
    transcript_revision: str | None,
    api_base_url: str | Callable[[], str] = DEFAULT_API_BASE_URL,
    event_id: str | None = None,
    occurred_at: str | None = None,
) -> dict[str, Any]:
    """Build the canonical thin payload for ``transcription.completed``."""
    resolved_base = api_base_url() if callable(api_base_url) else api_base_url
    return {
        "event": EVENT_TRANSCRIPTION_COMPLETED,
        "event_id": event_id or f"evt_{uuid.uuid4().hex}",
        "occurred_at": occurred_at or _now_iso(),
        "api_base_url": _api_base_url_text(resolved_base),
        "data": {
            "library_id": library_id,
            "recording_key": recording_key,
            "ref": format_recording_ref(library_id, recording_key),
            "permalink": format_recording_permalink(library_id, recording_key),
            "transcript_revision": transcript_revision,
        },
    }


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Never follow a redirect from an explicitly allowed webhook target."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401
        raise urllib.error.HTTPError(
            req.full_url, code, "event hook webhook redirects are not allowed", headers, fp
        )


def post_event_webhook(url: str, body: bytes, *, timeout: float) -> None:
    """POST one JSON payload to the already-validated webhook URL."""
    request = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/json; charset=utf-8",
            "User-Agent": "PlugScribe-EventHook/1.0",
        },
    )
    opener = urllib.request.build_opener(_NoRedirect())
    with opener.open(request, timeout=timeout) as response:
        status = getattr(response, "status", None)
        if status is not None and not 200 <= int(status) < 300:
            raise RuntimeError(f"webhook returned HTTP {status}")


@dataclass(frozen=True)
class DeliveryResult:
    target: str
    ok: bool
    detail: str = ""


class EventHookDispatcher:
    """Queue local hook deliveries onto one daemon thread.

    ``emit`` only enqueues and returns.  All HTTP / subprocess work, including
    timeouts and failure logging, happens on the worker thread and cannot alter
    the recording task state.
    """

    def __init__(
        self,
        config: EventHookConfig,
        *,
        api_base_url: str | Callable[[], str] = DEFAULT_API_BASE_URL,
        logger: logging.Logger | None = None,
    ):
        self.config = config
        self._api_base_url = api_base_url
        self._logger = logger or _LOGGER
        self._queue: queue.Queue[dict[str, Any] | None] = queue.Queue()
        self._worker: threading.Thread | None = None
        self._lock = threading.Lock()
        self._closed = False

    @property
    def enabled(self) -> bool:
        return bool(
            self.config.enabled
            and self.config.events
            and (self.config.webhook_url or self.config.command)
        )

    def emit(
        self,
        event: str,
        *,
        library_id: str,
        recording_key: str,
        transcript_revision: str | None = None,
    ) -> bool:
        if not self.config.enabled or event not in self.config.events:
            return False
        if not self.config.webhook_url and not self.config.command:
            self._warn(
                "event_hook.no_target",
                target="none",
                event_id=None,
                detail="event_hook enabled but no webhook_url or command configured",
                event_name=event,
            )
            return False
        try:
            payload = build_transcription_completed_payload(
                library_id=library_id,
                recording_key=recording_key,
                transcript_revision=transcript_revision,
                api_base_url=self._api_base_url,
            )
        except Exception as error:  # never let payload construction break a task
            self._warn(
                "event_hook.payload_failed",
                target="none",
                event_id=None,
                detail=f"{type(error).__name__}: {error}",
                event_name=event,
            )
            return False
        with self._lock:
            if self._closed:
                return False
            if self._worker is None or not self._worker.is_alive():
                self._worker = threading.Thread(
                    target=self._run, name="plugscribe-event-hook", daemon=True
                )
                self._worker.start()
            self._queue.put(payload)
        return True

    def wait_until_idle(self, timeout: float = 5.0) -> bool:
        """Test/ergonomics helper: wait for queued deliveries to finish."""
        deadline = time.monotonic() + timeout
        while self._queue.unfinished_tasks:
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.01)
        return True

    def close(self, timeout: float = 1.0) -> None:
        with self._lock:
            self._closed = True
            worker = self._worker
            if worker is not None and worker.is_alive():
                self._queue.put(None)
        if worker is not None and worker is not threading.current_thread():
            worker.join(timeout)

    def _run(self) -> None:
        while True:
            payload = self._queue.get()
            try:
                if payload is None:
                    return
                self._deliver(payload)
            except Exception as error:  # defensive outer boundary
                self._warn(
                    "event_hook.unexpected_error",
                    target="unknown",
                    event_id=payload.get("event_id") if isinstance(payload, dict) else None,
                    detail=f"{type(error).__name__}: {error}",
                )
            finally:
                self._queue.task_done()

    def _deliver(self, payload: dict[str, Any]) -> list[DeliveryResult]:
        payload_text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        body = payload_text.encode("utf-8")
        results: list[DeliveryResult] = []
        if self.config.webhook_url:
            try:
                url = validate_webhook_url(
                    self.config.webhook_url, allow_remote=self.config.allow_remote_webhook
                )
                post_event_webhook(url, body, timeout=self.config.timeout_seconds)
                results.append(DeliveryResult("webhook", True))
            except Exception as error:
                detail = self._error_detail(error, self.config.timeout_seconds)
                self._warn(
                    "event_hook.webhook_failed",
                    target="webhook",
                    event_id=payload.get("event_id"),
                    detail=detail,
                )
                results.append(DeliveryResult("webhook", False, detail))
        if self.config.command:
            try:
                completed = subprocess.run(
                    self.config.command,
                    input=payload_text,
                    text=True,
                    capture_output=True,
                    timeout=self.config.timeout_seconds,
                    shell=False,
                    check=False,
                )
                if completed.returncode != 0:
                    stderr = (completed.stderr or "").strip()[:500]
                    detail = f"exit {completed.returncode}" + (f": {stderr}" if stderr else "")
                    self._warn(
                        "event_hook.command_failed",
                        target="command",
                        event_id=payload.get("event_id"),
                        detail=detail,
                    )
                    results.append(DeliveryResult("command", False, detail))
                else:
                    results.append(DeliveryResult("command", True))
            except Exception as error:
                detail = self._error_detail(error, self.config.timeout_seconds)
                self._warn(
                    "event_hook.command_failed",
                    target="command",
                    event_id=payload.get("event_id"),
                    detail=detail,
                )
                results.append(DeliveryResult("command", False, detail))
        return results

    @staticmethod
    def _error_detail(error: BaseException, timeout_seconds: float | None = None) -> str:
        if isinstance(error, subprocess.TimeoutExpired):
            return f"timeout after {error.timeout}s"
        if isinstance(error, TimeoutError) or (
            isinstance(error, urllib.error.URLError)
            and isinstance(getattr(error, "reason", None), TimeoutError)
        ):
            return f"timeout after {timeout_seconds:g}s" if timeout_seconds is not None else "timeout"
        if isinstance(error, urllib.error.HTTPError):
            try:
                error.close()
            except Exception:
                pass
            return f"HTTP {error.code}: {error.reason}"
        return f"{type(error).__name__}: {error}"

    def _warn(
        self,
        code: str,
        *,
        target: str,
        event_id: str | None,
        detail: str,
        **extra: Any,
    ) -> None:
        record: dict[str, Any] = {
            "kind": "event_hook",
            "level": "warning",
            "code": code,
            "target": target,
            "event_id": event_id,
            "detail": detail[:1000],
        }
        record.update(extra)
        self._logger.warning(json.dumps(record, ensure_ascii=False, separators=(",", ":")))

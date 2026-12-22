"""Stable recording references and library identity.

The external reference is an opaque text value::

    ps:<library_id>:<recording_key>

``library_id`` is a per-library constant whose format is ``v_`` followed by
10 Crockford Base32 characters.  ``recording_key`` is the existing full
``content_hash`` of the original audio bytes (64 lowercase hex characters).
The only clickable locator is built from the virtual placeholder origin
``http://plugscribe.internal``; the real host never enters a citation.
"""

from __future__ import annotations

import json
import math
import re
import secrets
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple
from urllib.parse import urlencode

from .util import atomic_write_json

if TYPE_CHECKING:
    from .db import Database


PUBLIC_CANONICAL_ORIGIN = "http://plugscribe.internal"
LIBRARY_ID_STATE_KEY = "library_id"
LIBRARY_FILE_NAME = "library.json"

CROCKFORD_BASE32 = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
_LIBRARY_ID_RE = re.compile(r"^v_[0-9A-HJKMNP-TV-Z]{10}$")
_RECORDING_KEY_RE = re.compile(r"^[0-9a-f]{64}$")
_TIME_ANCHOR_RE = re.compile(r"^\d+(?:\.\d{1,3})?$")


class RecordingRefError(ValueError):
    """The supplied value is not a valid recording reference."""


class LibraryMismatchError(RecordingRefError):
    """A well-formed reference points at a library other than the current one."""

    def __init__(self, requested_library_id: str, current_library_id: str):
        self.requested_library_id = requested_library_id
        self.current_library_id = current_library_id
        super().__init__(
            f"library_id 不属于当前录音库：请求 {requested_library_id}，当前 {current_library_id}"
        )


class LibraryIdentityError(RuntimeError):
    """The stored library identity is malformed or has conflicting copies."""


class RecordingRef(NamedTuple):
    library_id: str | None
    recording_key: str

    @property
    def ref(self) -> str:
        if self.library_id is None:
            raise ValueError("裸 recording_key 没有完整引用，需先与当前 library_id 组合")
        return format_recording_ref(self.library_id, self.recording_key)


def is_valid_library_id(value: object) -> bool:
    return isinstance(value, str) and bool(_LIBRARY_ID_RE.fullmatch(value))


def is_valid_recording_key(value: object) -> bool:
    return isinstance(value, str) and bool(_RECORDING_KEY_RE.fullmatch(value))


def validate_library_id(value: object) -> str:
    if not is_valid_library_id(value):
        raise ValueError(f"无效的 library_id：{value!r}")
    return str(value)


def validate_recording_key(value: object) -> str:
    if not is_valid_recording_key(value):
        raise ValueError(f"无效的 recording_key：{value!r}")
    return str(value)


def new_library_id() -> str:
    """Generate an immutable library id (v_ + 10 Crockford Base32 chars)."""
    return "v_" + "".join(secrets.choice(CROCKFORD_BASE32) for _ in range(10))


def parse_recording_ref(value: str) -> RecordingRef:
    """Parse a logical recording reference.

    Accepted forms:

    * ``ps:<library_id>:<recording_key>`` (canonical)
    * ``<library_id>:<recording_key>`` (no scheme)
    * ``<recording_key>`` (bare key, meaning the current library)

    URLs and any other locator text are rejected.  The return value is a
    :class:`RecordingRef`; ``library_id`` is ``None`` only for the bare-key
    form.  Call :func:`resolve_recording_ref` before touching a database.
    """
    if not isinstance(value, str):
        raise RecordingRefError("录音引用必须是字符串")
    text = value.strip()
    if not text:
        raise RecordingRefError("录音引用为空")
    if "://" in text:
        raise RecordingRefError("录音引用不接受 URL 或定位符；请存 ps:<library_id>:<recording_key>")
    body = text[3:] if text[:3].lower() == "ps:" else text
    if not body or any(char in body for char in "/?#"):
        raise RecordingRefError(f"无法解析录音引用：{value!r}")
    parts = body.split(":")
    if len(parts) == 1:
        return RecordingRef(None, validate_recording_key(parts[0]))
    if len(parts) == 2:
        return RecordingRef(validate_library_id(parts[0]), validate_recording_key(parts[1]))
    raise RecordingRefError(f"无法解析录音引用：{value!r}")


def resolve_recording_ref(value: str, current_library_id: str) -> RecordingRef:
    """Parse and enforce the current-library scope before any lookup.

    A bare key is scoped to the current library.  An explicit library id that
    differs from the current one raises :class:`LibraryMismatchError`; callers
    must return an error without querying the local library.
    """
    validate_library_id(current_library_id)
    parsed = parse_recording_ref(value)
    if parsed.library_id is not None and parsed.library_id != current_library_id:
        raise LibraryMismatchError(parsed.library_id, current_library_id)
    return RecordingRef(current_library_id, parsed.recording_key)


def format_recording_ref(library_id: str, recording_key: str) -> str:
    """Build the canonical logical reference ``ps:<library_id>:<recording_key>``."""
    validate_library_id(library_id)
    validate_recording_key(recording_key)
    return f"ps:{library_id}:{recording_key}"


def _milliseconds_to_seconds_text(milliseconds: int | float) -> str:
    if isinstance(milliseconds, bool) or not isinstance(milliseconds, (int, float)):
        raise ValueError("时间锚点必须是毫秒数值")
    value = int(round(milliseconds))
    if value < 0:
        raise ValueError("时间锚点不能是负数")
    whole, fraction = divmod(value, 1000)
    if fraction:
        return f"{whole}.{fraction:03d}".rstrip("0")
    return str(whole)


def format_recording_permalink(
    library_id: str,
    recording_key: str,
    *,
    start_ms: int | float | None = None,
    end_ms: int | float | None = None,
) -> str:
    """Build the placeholder-domain link, optionally with a timeline anchor."""
    validate_library_id(library_id)
    validate_recording_key(recording_key)
    if end_ms is not None and start_ms is None:
        raise ValueError("指定 end_ms 时必须同时给出 start_ms")
    base = f"{PUBLIC_CANONICAL_ORIGIN}/v/{library_id}/r/{recording_key}"
    query: list[tuple[str, str]] = []
    if start_ms is not None:
        query.append(("t", _milliseconds_to_seconds_text(start_ms)))
    if end_ms is not None:
        query.append(("end", _milliseconds_to_seconds_text(end_ms)))
    return f"{base}?{urlencode(query)}" if query else base


def parse_time_anchor(value: str | None) -> float | None:
    """Parse a ``?t=`` / ``?end=`` value: non-negative seconds, ≤3 decimals."""
    if value is None:
        return None
    if not isinstance(value, str) or not _TIME_ANCHOR_RE.fullmatch(value):
        raise ValueError("时间锚点必须是秒数（非负，最多 3 位小数）")
    seconds = float(value)
    if not math.isfinite(seconds):
        raise ValueError("时间锚点无效")
    return seconds


def format_time_anchor(seconds: float | int) -> str:
    """Format seconds as the canonical query-value text (at most 3 decimals)."""
    value = float(seconds)
    if not math.isfinite(value) or value < 0:
        raise ValueError("时间锚点无效")
    text = f"{value:.3f}".rstrip("0").rstrip(".")
    return text or "0"


def _read_library_file(path: Path) -> str | None:
    if not path.exists():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError) as error:
        raise LibraryIdentityError(f"无法读取 {path.name}：{error}") from error
    value = payload.get("library_id") if isinstance(payload, dict) else None
    if not is_valid_library_id(value):
        raise LibraryIdentityError(f"{path.name} 中的 library_id 无效：{value!r}")
    return str(value)


def ensure_library_identity(database: "Database") -> str:
    """Return the immutable library id, creating shared state and backup once.

    The id lives in ``app_state.library_id`` (not in every row) and a
    ``library.json`` backup sits beside the SQLite database.  If both exist
    but disagree, fail instead of silently picking one.
    """
    path = Path(database.path).parent / LIBRARY_FILE_NAME
    state = database.get_state(LIBRARY_ID_STATE_KEY)
    if state is not None and not is_valid_library_id(state):
        raise LibraryIdentityError(f"app_state.library_id 无效：{state!r}")
    file_value = _read_library_file(path)
    if state is not None and file_value is not None and state != file_value:
        raise LibraryIdentityError(
            f"library_id 冲突：app_state={state!r}，{LIBRARY_FILE_NAME}={file_value!r}"
        )
    value = state or file_value or new_library_id()
    if state != value:
        database.set_state(LIBRARY_ID_STATE_KEY, value)
    if file_value != value:
        atomic_write_json(path, {"library_id": value})
    return value

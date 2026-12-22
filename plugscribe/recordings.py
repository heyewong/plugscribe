"""Library-facing recording DTOs and query service.

This module deliberately contains no HTTP or UI code.  It is the stable
service layer the new client can call while the legacy task API remains.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from .chunking import probe_duration
from .db import Database
from .references import format_recording_permalink, format_recording_ref


def _row_dict(row: Any) -> dict[str, Any]:
    return {key: row[key] for key in row.keys()}


@lru_cache(maxsize=1024)
def _probe_imported_duration(path: str) -> float | None:
    try:
        return round(probe_duration(Path(path), "ffmpeg"), 3)
    except (OSError, RuntimeError, ValueError):
        return None


def _audio_duration(path: str | None) -> float | None:
    if not path or not Path(path).is_file():
        return None
    return _probe_imported_duration(path)


def _transcript_segments(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """Return the complete, UI-safe segment list from an engine result.

    The text preview is intentionally capped, but segment data must not be
    capped: it carries timestamps and MiniMax's speaker assignments.  Keep a
    small, stable shape so raw provider-specific fields are not exposed.
    """
    segments = payload.get("segments")
    if not isinstance(segments, list):
        return []
    result: list[dict[str, Any]] = []
    for segment in segments:
        if not isinstance(segment, dict):
            continue
        text = segment.get("text")
        if text is None:
            text = ""
        if not isinstance(text, str):
            text = str(text)
        start = segment.get("start", 0)
        end = segment.get("end", start)
        # Engine output is expected to be numeric.  Avoid returning provider
        # objects/strings that the client cannot render as timestamps.
        if not isinstance(start, (int, float)) or isinstance(start, bool):
            continue
        if not isinstance(end, (int, float)) or isinstance(end, bool):
            continue
        speaker = segment.get("speaker")
        if speaker is not None and not isinstance(speaker, (str, int, float)):
            speaker = str(speaker)
        result.append({"start": start, "end": end, "text": text, "speaker": speaker})
    return result


class RecordingService:
    def __init__(self, database: Database):
        self.db = database

    @staticmethod
    def _fallback_title(row: Any) -> str:
        return Path(str(row["original_filename"])).stem

    def _dto(self, row: Any, *, detail: bool = False) -> dict[str, Any]:
        value = _row_dict(row)
        title = value.get("topic_title") or self._fallback_title(row)
        sources = [_row_dict(item) for item in self.db.recording_sources(value["id"])]
        content_hash = str(value.get("content_hash") or "")
        library_id = self.db.get_state("library_id")
        try:
            recording_ref = format_recording_ref(library_id, content_hash) if library_id else None
            permalink = format_recording_permalink(library_id, content_hash) if library_id else None
        except ValueError:
            # A legacy row without a SHA-256 content hash has no public ref.
            recording_ref = None
            permalink = None
        dto = {
            "id": value["id"],
            "library_id": library_id,
            "ref": recording_ref,
            "recording_key": content_hash,
            "permalink": permalink,
            "topic_title": title,
            "original_filename": value["original_filename"],
            "recorded_at": value.get("source_mtime") or value.get("created_at"),
            "duration_seconds": _audio_duration(value.get("imported_path")),
            "processing_seconds": value.get("duration_seconds"),
            "source_size": value.get("source_size"),
            "stage": value.get("stage"),
            "status": value.get("status"),
            "title_source": value.get("title_source") or "fallback",
            "title_status": value.get("title_status") or "pending",
            "title_confidence": value.get("title_confidence"),
            "title_error": value.get("title_error"),
            "transcript_hash": value.get("transcript_hash"),
            "transcript_revision": value.get("transcript_hash"),
            "content_hash": content_hash,
            "imported_at": value.get("imported_at"),
            "completed_at": value.get("completed_at"),
            "last_error": value.get("last_error"),
            "device_id": sources[0].get("device_id") if sources else value.get("source_device_id"),
            "device_name": sources[0].get("device_name") if sources else None,
            "sources": sources,
        }
        if detail:
            dto.update({
                "source_path": value.get("source_path"),
                "imported_path": value.get("imported_path"),
                "result_path": value.get("result_path"),
                "output_dir": value.get("output_dir"),
                "artifacts": {key: value.get(f"{key}_path") for key in ("markdown", "txt", "srt") if value.get(f"{key}_path")},
                "retry_count": value.get("retry_count", 0),
                "failed_stage": value.get("failed_stage"),
            })
            preview = ""
            preview_segments = 0
            preview_processing = None
            speaker_names = {}
            transcript_segments: list[dict[str, Any]] = []
            path = value.get("result_path")
            if path and Path(path).is_file():
                try:
                    payload = json.loads(Path(path).read_text(encoding="utf-8"))
                    preview = str(payload.get("text") or "")[:12000]
                    transcript_segments = _transcript_segments(payload)
                    preview_segments = len(transcript_segments)
                    preview_processing = payload.get("processing")
                    speaker_names = payload.get("speaker_names") or {}
                except (OSError, ValueError, TypeError):
                    preview = ""
            dto["transcript_preview"] = preview
            dto["preview"] = {"text": preview, "segments": preview_segments,
                               "transcript_segments": transcript_segments,
                               "speaker_names": speaker_names,
                               "processing": preview_processing}
            title = self.db.title_for_task(value["id"])
            dto["title"] = _row_dict(title) if title else None
        return dto

    def list(self, *, query: str | None = None, status: str | None = None,
             limit: int = 100, offset: int = 0) -> dict[str, Any]:
        safe_limit = max(1, min(int(limit), 200))
        safe_offset = max(0, int(offset))
        rows = self.db.list_recordings(query=query, status=status, limit=safe_limit, offset=safe_offset)
        return {
            "items": [self._dto(row) for row in rows],
            "limit": safe_limit,
            "offset": safe_offset,
            "total": self.db.recording_count(query=query, status=status),
        }

    list_recordings = list

    def get(self, recording_id: str) -> dict[str, Any] | None:
        row = self.db.recording_by_id(recording_id)
        return self._dto(row, detail=True) if row is not None else None

    get_recording = get

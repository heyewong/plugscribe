"""Library-facing recording DTOs and query service.

This module deliberately contains no HTTP or UI code.  It is the stable
service layer the new client can call while the legacy task API remains.
"""

from __future__ import annotations

import json
from datetime import date, datetime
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


def _parse_date_bound(value: str | None, label: str) -> date | None:
    if value is None or not str(value).strip():
        return None
    text = str(value).strip()
    try:
        if len(text) == 10:
            return date.fromisoformat(text)
        return datetime.fromisoformat(text.replace("Z", "+00:00")).date()
    except ValueError as error:
        raise ValueError(f"{label} 必须是 YYYY-MM-DD 或 ISO8601 日期") from error


def _matching_snippet(text: str, needle: str, *, radius: int = 60) -> str:
    """Return a short context window around the first case-insensitive match."""
    lowered = text.lower()
    index = lowered.find(needle.lower())
    if index < 0:
        return ""
    start = max(0, index - radius)
    end = min(len(text), index + len(needle) + radius)
    result = text[start:end].strip()
    if start > 0:
        result = "…" + result
    if end < len(text):
        result += "…"
    return result


def _payload_summary(payload: dict[str, Any]) -> str:
    for key in ("summary", "ai_summary", "abstract"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    preview = payload.get("preview")
    if isinstance(preview, dict):
        for key in ("summary", "ai_summary", "abstract"):
            value = preview.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    return ""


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

    @staticmethod
    def _result_payload(row: Any) -> dict[str, Any] | None:
        path = row["result_path"] if "result_path" in row.keys() else None
        if not path:
            return None
        try:
            payload = json.loads(Path(str(path)).read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            return None
        return payload if isinstance(payload, dict) else None

    def search(
        self,
        *,
        library_id: str,
        query: str | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
        limit: int = 10,
        offset: int = 0,
    ) -> dict[str, Any]:
        """Read-only metadata/content search for the MCP layer.

        The response intentionally contains only metadata, short snippets and
        timestamped segment matches; it never returns the complete transcript
        or any local path.
        """
        from .references import is_valid_library_id

        if not is_valid_library_id(library_id):
            raise ValueError("无效的 library_id")
        low = _parse_date_bound(date_from, "date_from")
        high = _parse_date_bound(date_to, "date_to")
        if low is not None and high is not None and low > high:
            raise ValueError("date_from 不能晚于 date_to")
        safe_limit = max(1, min(int(limit), 100))
        safe_offset = max(0, int(offset))
        needle = str(query or "").strip()
        needle_cf = needle.casefold()

        rows: list[Any] = []
        cursor = 0
        while True:
            page = self.db.list_recordings(limit=500, offset=cursor)
            if not page:
                break
            rows.extend(page)
            if len(page) < 500:
                break
            cursor += len(page)

        matched: list[dict[str, Any]] = []
        for row in rows:
            recorded_at = row["source_mtime"] or row["created_at"]
            recorded_date: date | None = None
            try:
                recorded_date = date.fromisoformat(str(recorded_at)[:10])
            except (TypeError, ValueError):
                recorded_date = None
            if low is not None and (recorded_date is None or recorded_date < low):
                continue
            if high is not None and (recorded_date is None or recorded_date > high):
                continue

            title = str(row["topic_title"] or Path(str(row["original_filename"])).stem)
            matched_segments: list[dict[str, Any]] = []
            snippet: str | None = None
            matched_segment_count = 0

            if needle_cf:
                payload = self._result_payload(row)
                segments = _transcript_segments(payload or {})
                summary = _payload_summary(payload or {})
                title_hit = needle_cf in title.casefold()
                summary_hit = bool(summary) and needle_cf in summary.casefold()
                for segment in segments:
                    text = str(segment.get("text") or "")
                    if needle_cf not in text.casefold():
                        continue
                    matched_segment_count += 1
                    if len(matched_segments) >= 10:
                        continue
                    start_ms = int(round(float(segment["start"]) * 1000))
                    end_ms = int(round(float(segment["end"]) * 1000))
                    matched_segments.append({
                        "start_ms": start_ms,
                        "end_ms": end_ms,
                        "quote": _matching_snippet(text, needle) or text[:240],
                        "permalink": format_recording_permalink(
                            library_id, str(row["content_hash"]),
                            start_ms=start_ms, end_ms=end_ms,
                        ),
                    })
                full_text = str((payload or {}).get("text") or "")
                text_hit = bool(full_text) and needle_cf in full_text.casefold()
                if not title_hit and not summary_hit and not matched_segments and not text_hit:
                    continue
                if matched_segments:
                    snippet = matched_segments[0]["quote"]
                elif summary_hit:
                    snippet = _matching_snippet(summary, needle) or summary[:240]
                elif title_hit:
                    snippet = title[:240]
                elif text_hit:
                    snippet = _matching_snippet(full_text, needle) or full_text[:240]

            reference = format_recording_ref(library_id, str(row["content_hash"]))
            item: dict[str, Any] = {
                "library_id": library_id,
                "recording_key": str(row["content_hash"]),
                "ref": reference,
                "title": title,
                "recorded_at": recorded_at,
                "duration_seconds": _audio_duration(row["imported_path"]),
                "permalink": format_recording_permalink(library_id, str(row["content_hash"])),
                "transcript_revision": row["transcript_hash"],
                "snippet": snippet,
                "matched_segments": matched_segments,
            }
            if matched_segment_count > len(matched_segments):
                item["matched_segment_total"] = matched_segment_count
            matched.append(item)

        total = len(matched)
        return {
            "library_id": library_id,
            "query": needle,
            "date_from": str(date_from) if date_from is not None else None,
            "date_to": str(date_to) if date_to is not None else None,
            "total": total,
            "limit": safe_limit,
            "offset": safe_offset,
            "items": matched[safe_offset:safe_offset + safe_limit],
        }

    search_recordings = search

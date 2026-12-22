"""A read-only Model Context Protocol server for a local PlugScribe library.

The server is a thin HTTP wrapper: it never opens ``plugscribe.sqlite3``.  It
talks to the existing loopback ``/api/v1`` read endpoints and only exposes
libraries explicitly listed in ``mcp.allowed_library_ids``.
"""

from __future__ import annotations

import argparse
import json
import logging
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, TextIO
from urllib.parse import urlsplit

from . import __version__
from . import runtime_endpoint
from .config import Config
from .references import (
    LIBRARY_FILE_NAME,
    format_recording_permalink,
    format_recording_ref,
    is_valid_library_id,
    parse_recording_ref,
)


_LOG = logging.getLogger("plugscribe.mcp")
SERVER_NAME = "plugscribe-mcp"
SUPPORTED_PROTOCOL_VERSIONS = ("2025-06-18", "2025-11-25", "2025-03-26", "2024-11-05")


class McpStartupError(RuntimeError):
    """The local MCP configuration cannot be started safely."""


class ToolFailure(RuntimeError):
    """A domain/validation error reported as an MCP tool error result."""

    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(message)


class ApiUnavailable(RuntimeError):
    """The loopback PlugScribe HTTP service is not reachable."""

    def __init__(self, base_url: str):
        self.base_url = base_url
        super().__init__(f"PlugScribe local service is not running on {base_url}")


class ApiResponseError(RuntimeError):
    """The loopback API returned a non-success HTTP status."""

    def __init__(self, status: int, message: str, payload: Any = None):
        self.status = status
        self.payload = payload
        super().__init__(f"PlugScribe API error (HTTP {status}): {message}")


class PlugScribeApiClient:
    """Read-only JSON client for the existing local /api/v1 endpoints."""

    def __init__(self, base_url: str, *, timeout: float = 10.0):
        self.base_url = str(base_url).rstrip("/")
        self.timeout = timeout

    def get_json(self, path: str, params: dict[str, Any] | None = None) -> Any:
        query = {key: value for key, value in (params or {}).items() if value is not None}
        url = self.base_url + path
        if query:
            url += "?" + urllib.parse.urlencode(query)
        try:
            with urllib.request.urlopen(url, timeout=self.timeout) as response:
                raw = response.read()
        except urllib.error.HTTPError as error:
            raw_error = error.read()
            try:
                payload = json.loads(raw_error.decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                payload = None
            message = ""
            if isinstance(payload, dict):
                message = str(payload.get("error") or payload.get("message") or "")
            raise ApiResponseError(error.code, message or str(error.reason), payload) from error
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            raise ApiUnavailable(self.base_url) from error
        try:
            return json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as error:
            raise ApiResponseError(500, "PlugScribe API returned invalid JSON") from error


def read_local_library_id(app_data_dir: Path) -> str:
    """Read the immutable library_id from ``app_data_dir/library.json``."""
    path = Path(app_data_dir) / LIBRARY_FILE_NAME
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError) as error:
        raise McpStartupError(f"无法读取 {path}：{error}") from error
    value = payload.get("library_id") if isinstance(payload, dict) else None
    if not is_valid_library_id(value):
        raise McpStartupError(f"{path} 中的 library_id 无效：{value!r}")
    return str(value)


def resolve_api_base_url(config: Config, local_library_id: str | None) -> str:
    """Find the live loopback URL, including the Windows shell's random port."""
    if local_library_id:
        record = runtime_endpoint.read(config.app_data_dir)
        if record and record.get("library_id") == local_library_id:
            candidate = str(record.get("api_base_url") or "").strip().rstrip("/")
            parsed = urlsplit(candidate)
            if parsed.scheme in {"http", "https"} and parsed.hostname and not (
                parsed.username or parsed.password or parsed.query or parsed.fragment
            ):
                return candidate
    return config.mcp.api_base_url


def _display_title(record: dict[str, Any]) -> str:
    value = record.get("topic_title")
    if isinstance(value, str) and value.strip():
        return value.strip()
    raw = record.get("title")
    if isinstance(raw, str) and raw.strip():
        return raw.strip()
    if isinstance(raw, dict):
        nested = raw.get("title")
        if isinstance(nested, str) and nested.strip():
            return nested.strip()
    filename = str(record.get("original_filename") or "").strip()
    return Path(filename).stem if filename else "未命名录音"


def _summary_from_detail(detail: dict[str, Any]) -> str | None:
    for key in ("summary", "ai_summary", "abstract"):
        value = detail.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    preview = detail.get("preview")
    if isinstance(preview, dict):
        for key in ("summary", "ai_summary", "abstract"):
            value = preview.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    return None


def _clock_ms(milliseconds: int) -> str:
    total_ms = max(0, int(milliseconds))
    seconds, millis = divmod(total_ms, 1000)
    hours, remainder = divmod(seconds, 3600)
    minutes, secs = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}.{millis:03d}"


def _speaker_label(speaker: Any, names: dict[str, Any]) -> str:
    named = names.get(str(speaker))
    if isinstance(named, str) and named.strip():
        return named.strip()
    text = str(speaker).strip() if speaker is not None else ""
    match = re.match(r"^(?:speaker[_ -]?|s)(\d+)$", text, re.IGNORECASE)
    if match:
        return f"说话人 {match.group(1)}"
    return text


def _optional_ms(value: Any, name: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool):
        raise ToolFailure("invalid_params", f"{name} must be a non-negative integer")
    try:
        number = int(value)
    except (TypeError, ValueError) as error:
        raise ToolFailure("invalid_params", f"{name} must be a non-negative integer") from error
    if number < 0:
        raise ToolFailure("invalid_params", f"{name} must be a non-negative integer")
    return number


class McpServer:
    """MCP JSON-RPC server exposed over newline-delimited stdio."""

    def __init__(
        self,
        config: Config,
        *,
        local_library_id: str | None = None,
        api_client: PlugScribeApiClient | None = None,
    ):
        self.config = config
        self.mcp = config.mcp
        self.local_library_id = local_library_id
        self.allowed_library_ids = frozenset(config.mcp.allowed_library_ids)
        if api_client is not None:
            self.api_base_url = getattr(api_client, "base_url", config.mcp.api_base_url)
            self.api = api_client
        else:
            self.api_base_url = resolve_api_base_url(config, local_library_id)
            self.api = PlugScribeApiClient(self.api_base_url)

    def tool_definitions(self) -> list[dict[str, Any]]:
        if not self.mcp.enabled:
            return []
        return [
            {
                "name": "list_libraries",
                "description": "List PlugScribe recording libraries authorized by mcp.allowed_library_ids.",
                "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
                "annotations": {"readOnlyHint": True},
            },
            {
                "name": "search_recordings",
                "description": (
                    "Search an authorized PlugScribe library by keyword (title/summary/transcript) "
                    "and/or recorded date range. Returns metadata plus short snippets and "
                    "time-anchored permalinks, never the full transcript."
                ),
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "library_id": {"type": "string"},
                        "query": {"type": "string"},
                        "date_from": {"type": "string", "description": "YYYY-MM-DD or ISO8601 date"},
                        "date_to": {"type": "string", "description": "YYYY-MM-DD or ISO8601 date"},
                        "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 10},
                    },
                    "required": ["library_id"],
                    "additionalProperties": False,
                },
                "annotations": {"readOnlyHint": True},
            },
            {
                "name": "get_recording",
                "description": (
                    "Get metadata, optional AI summary and transcript_revision for one recording "
                    "using its ps:<library_id>:<recording_key> reference."
                ),
                "inputSchema": {
                    "type": "object",
                    "properties": {"ref": {"type": "string"}},
                    "required": ["ref"],
                    "additionalProperties": False,
                },
                "annotations": {"readOnlyHint": True},
            },
            {
                "name": "get_transcript",
                "description": (
                    "Get the timestamped transcript with speaker labels for one recording. "
                    "Use start_ms/end_ms to page through transcripts larger than max_transcript_chars."
                ),
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "ref": {"type": "string"},
                        "start_ms": {"type": "integer", "minimum": 0},
                        "end_ms": {"type": "integer", "minimum": 0},
                        "format": {"type": "string", "enum": ["markdown", "text"], "default": "markdown"},
                    },
                    "required": ["ref"],
                    "additionalProperties": False,
                },
                "annotations": {"readOnlyHint": True},
            },
        ]

    @staticmethod
    def _tool_error(code: str, message: str, *, hint: str | None = None) -> dict[str, Any]:
        text = f"{code}: {message}"
        if hint:
            text += f"\n{hint}"
        structured: dict[str, Any] = {"error": {"code": code, "message": message}}
        if hint:
            structured["error"]["hint"] = hint
        return {
            "content": [{"type": "text", "text": text}],
            "structuredContent": structured,
            "isError": True,
        }

    @staticmethod
    def _ok(structured: dict[str, Any], text: str) -> dict[str, Any]:
        return {
            "content": [{"type": "text", "text": text}],
            "structuredContent": structured,
            "isError": False,
        }

    def _require_library(self, value: Any) -> str:
        if not isinstance(value, str) or not value.strip():
            raise ToolFailure("invalid_params", "library_id is required")
        library_id = value.strip()
        if library_id not in self.allowed_library_ids:
            raise ToolFailure(
                "permission_denied",
                f"library_id {library_id} is not in mcp.allowed_library_ids",
            )
        return library_id

    def _parse_ref(self, value: Any) -> Any:
        if not isinstance(value, str) or not value.strip():
            raise ToolFailure("invalid_params", "ref is required")
        try:
            parsed = parse_recording_ref(value)
        except ValueError as error:
            raise ToolFailure("invalid_ref", str(error)) from error
        if parsed.library_id is None:
            raise ToolFailure("invalid_ref", "ref must include a library_id: ps:<library_id>:<recording_key>")
        if parsed.library_id not in self.allowed_library_ids:
            raise ToolFailure(
                "permission_denied",
                f"library_id {parsed.library_id} is not in mcp.allowed_library_ids",
            )
        return parsed

    def _get_recording_detail(self, parsed: Any) -> dict[str, Any]:
        path = (
            f"/api/v1/libraries/{urllib.parse.quote(parsed.library_id, safe='')}"
            f"/recordings/{parsed.recording_key}"
        )
        detail = self.api.get_json(path)
        if not isinstance(detail, dict):
            raise ToolFailure("api_error", "PlugScribe API returned an invalid recording object")
        return detail

    def _tool_list_libraries(self) -> dict[str, Any]:
        payload = self.api.get_json("/api/v1/libraries")
        raw_items = payload.get("items") if isinstance(payload, dict) else []
        libraries: list[dict[str, Any]] = []
        for item in raw_items if isinstance(raw_items, list) else []:
            if not isinstance(item, dict):
                continue
            library_id = item.get("library_id")
            if library_id not in self.allowed_library_ids:
                continue
            libraries.append({
                "library_id": library_id,
                "display_name": str(item.get("display_name") or "PlugScribe 录音库"),
                "recording_count": int(item.get("recording_count") or 0),
            })
        text = "\n".join(
            f"- {item['display_name']} ({item['library_id']}): {item['recording_count']} recordings"
            for item in libraries
        ) or "No authorized PlugScribe libraries."
        return self._ok({"libraries": libraries, "count": len(libraries)}, text)

    def _search_item(self, item: dict[str, Any], library_id: str) -> dict[str, Any]:
        result: dict[str, Any] = {
            "library_id": str(item.get("library_id") or library_id),
            "recording_key": str(item.get("recording_key") or ""),
            "ref": str(item.get("ref") or ""),
            "title": str(item.get("title") or ""),
            "recorded_at": item.get("recorded_at"),
            "duration_seconds": item.get("duration_seconds"),
            "permalink": str(item.get("permalink") or ""),
            "transcript_revision": item.get("transcript_revision"),
            "snippet": item.get("snippet"),
        }
        segments: list[dict[str, Any]] = []
        raw_segments = item.get("matched_segments")
        if isinstance(raw_segments, list):
            for raw in raw_segments:
                if not isinstance(raw, dict):
                    continue
                segments.append({
                    "start_ms": raw.get("start_ms"),
                    "end_ms": raw.get("end_ms"),
                    "quote": str(raw.get("quote") or ""),
                    "permalink": str(raw.get("permalink") or ""),
                })
        result["matched_segments"] = segments
        if "matched_segment_total" in item:
            result["matched_segment_total"] = item["matched_segment_total"]
        return result

    @staticmethod
    def _search_text(result: dict[str, Any]) -> str:
        items = result.get("items", [])
        if not items:
            return "No recordings matched."
        lines = [f"{result.get('total', len(items))} recording(s) matched."]
        for item in items:
            duration = item.get("duration_seconds")
            duration_text = f"{duration}s" if isinstance(duration, (int, float)) else "duration unknown"
            lines.append(
                f"- {item.get('title')} ({item.get('recorded_at')}, {duration_text})\n"
                f"  ref: {item.get('ref')}\n"
                f"  permalink: {item.get('permalink')}"
            )
            if item.get("snippet"):
                lines.append(f"  snippet: {item['snippet']}")
            for segment in item.get("matched_segments", []):
                lines.append(
                    f"  - {segment.get('start_ms')}–{segment.get('end_ms')} ms: "
                    f"{segment.get('quote')} — {segment.get('permalink')}"
                )
        return "\n".join(lines)

    def _tool_search_recordings(self, arguments: dict[str, Any]) -> dict[str, Any]:
        library_id = self._require_library(arguments.get("library_id"))
        query = arguments.get("query")
        if query is not None and not isinstance(query, str):
            raise ToolFailure("invalid_params", "query must be a string")
        date_from = arguments.get("date_from")
        date_to = arguments.get("date_to")
        if date_from is not None and not isinstance(date_from, str):
            raise ToolFailure("invalid_params", "date_from must be a string")
        if date_to is not None and not isinstance(date_to, str):
            raise ToolFailure("invalid_params", "date_to must be a string")
        limit = arguments.get("limit", 10)
        if isinstance(limit, bool):
            raise ToolFailure("invalid_params", "limit must be an integer between 1 and 100")
        try:
            limit = int(limit)
        except (TypeError, ValueError) as error:
            raise ToolFailure("invalid_params", "limit must be an integer between 1 and 100") from error
        if not 1 <= limit <= 100:
            raise ToolFailure("invalid_params", "limit must be an integer between 1 and 100")
        path = (
            f"/api/v1/libraries/{urllib.parse.quote(library_id, safe='')}/recordings"
        )
        payload = self.api.get_json(path, {
            "q": query if query and query.strip() else None,
            "date_from": date_from,
            "date_to": date_to,
            "limit": limit,
        })
        if not isinstance(payload, dict):
            raise ToolFailure("api_error", "PlugScribe API returned an invalid search response")
        raw_items = payload.get("items")
        items = [
            self._search_item(item, library_id)
            for item in (raw_items if isinstance(raw_items, list) else [])
            if isinstance(item, dict)
        ]
        structured = {
            "library_id": library_id,
            "query": query,
            "date_from": date_from,
            "date_to": date_to,
            "total": int(payload.get("total", len(items))),
            "count": len(items),
            "items": items,
        }
        return self._ok(structured, self._search_text(structured))

    @staticmethod
    def _recording_metadata(detail: dict[str, Any], parsed: Any) -> dict[str, Any]:
        ref = str(detail.get("ref") or format_recording_ref(parsed.library_id, parsed.recording_key))
        permalink = str(detail.get("permalink") or format_recording_permalink(
            parsed.library_id, parsed.recording_key
        ))
        preview = detail.get("preview") if isinstance(detail.get("preview"), dict) else {}
        return {
            "library_id": parsed.library_id,
            "recording_key": parsed.recording_key,
            "ref": ref,
            "title": _display_title(detail),
            "recorded_at": detail.get("recorded_at"),
            "duration_seconds": detail.get("duration_seconds"),
            "permalink": permalink,
            "transcript_revision": detail.get("transcript_revision") or detail.get("transcript_hash"),
            "summary": _summary_from_detail(detail),
            "title_source": detail.get("title_source"),
            "title_status": detail.get("title_status"),
            "stage": detail.get("stage"),
            "status": detail.get("status"),
            "source_size": detail.get("source_size"),
            "imported_at": detail.get("imported_at"),
            "completed_at": detail.get("completed_at"),
            "transcript_available": bool(preview.get("transcript_segments") or preview.get("text") or detail.get("transcript_preview")),
            "source_count": len(detail.get("sources") or []),
        }

    def _tool_get_recording(self, arguments: dict[str, Any]) -> dict[str, Any]:
        parsed = self._parse_ref(arguments.get("ref"))
        detail = self._get_recording_detail(parsed)
        metadata = self._recording_metadata(detail, parsed)
        lines = [
            f"# {metadata['title']}",
            f"ref: {metadata['ref']}",
            f"recorded_at: {metadata['recorded_at']}",
            f"duration_seconds: {metadata['duration_seconds']}",
            f"permalink: {metadata['permalink']}",
            f"transcript_revision: {metadata['transcript_revision']}",
        ]
        if metadata.get("summary"):
            lines.extend(["", "## 摘要", "", metadata["summary"]])
        lines.extend(["", "Call get_transcript with this ref to read the transcript."])
        return self._ok(metadata, "\n".join(lines))

    def _render_transcript(
        self, detail: dict[str, Any], parsed: Any, *,
        start_ms: int | None,
        end_ms: int | None,
        output_format: str,
    ) -> dict[str, Any]:
        preview = detail.get("preview") if isinstance(detail.get("preview"), dict) else {}
        segments = preview.get("transcript_segments")
        segments = segments if isinstance(segments, list) else []
        names = preview.get("speaker_names")
        names = names if isinstance(names, dict) else {}
        metadata = self._recording_metadata(detail, parsed)

        body_lines: list[str] = []
        line_starts: list[int] = []
        for segment in segments:
            if not isinstance(segment, dict):
                continue
            try:
                seg_start = max(0, int(round(float(segment.get("start", 0)) * 1000)))
                seg_end = max(seg_start, int(round(float(segment.get("end", segment.get("start", 0))) * 1000)))
            except (TypeError, ValueError):
                continue
            if start_ms is not None and seg_end <= start_ms:
                continue
            if end_ms is not None and seg_start >= end_ms:
                continue
            text = str(segment.get("text") or "").strip()
            if not text:
                continue
            speaker = _speaker_label(segment.get("speaker"), names)
            if output_format == "markdown":
                prefix = f"- `[{_clock_ms(seg_start)}]`"
                if speaker:
                    prefix += f" **{speaker}**"
                body_lines.append(f"{prefix}：{text}")
            else:
                prefix = f"[{_clock_ms(seg_start)}]"
                if speaker:
                    prefix += f" {speaker}:"
                body_lines.append(f"{prefix} {text}")
            line_starts.append(seg_start)

        raw_text = str(preview.get("text") or detail.get("transcript_preview") or "")
        if not body_lines and not segments and raw_text.strip():
            if start_ms is not None or end_ms is not None:
                raise ToolFailure("no_timestamped_text", "This recording has text but no timestamped segments; omit start_ms/end_ms to read it.")
            if output_format == "markdown":
                body_lines = [raw_text.strip()]
            else:
                body_lines = [raw_text.strip()]

        if output_format == "markdown":
            header = [
                f"# {metadata['title']}", "",
                f"- ref: {metadata['ref']}",
                f"- transcript_revision: {metadata['transcript_revision']}",
                "",
                "## 逐字稿",
                "",
            ]
        else:
            header = [
                metadata["title"],
                f"ref: {metadata['ref']}",
                f"transcript_revision: {metadata['transcript_revision']}",
            ]
        prefix_text = "\n".join(header) + ("\n" if output_format == "text" else "")
        body = "\n".join(body_lines)
        full = prefix_text + body
        maximum = self.mcp.max_transcript_chars
        truncated = len(full) > maximum
        next_start_ms: int | None = None
        if truncated:
            used = prefix_text
            kept = 0
            for index, line in enumerate(body_lines):
                candidate = used + line + ("\n" if index < len(body_lines) - 1 else "")
                if len(candidate) > maximum:
                    next_start_ms = line_starts[index] if index < len(line_starts) else None
                    break
                used = candidate
                kept = index + 1
            if kept == 0:
                transcript = full[:maximum]
                next_start_ms = line_starts[0] if line_starts else None
            else:
                transcript = used.rstrip("\n")
            notice = (
                f"逐字稿已按 max_transcript_chars={maximum} 截断。"
                "请使用 start_ms / end_ms 分段读取"
                + (f"，可从 start_ms={next_start_ms} 继续。" if next_start_ms is not None else "。")
            )
        else:
            transcript = full
            notice = None
        structured = {
            "library_id": parsed.library_id,
            "recording_key": parsed.recording_key,
            "ref": metadata["ref"],
            "title": metadata["title"],
            "transcript_revision": metadata["transcript_revision"],
            "format": output_format,
            "start_ms": start_ms,
            "end_ms": end_ms,
            "transcript": transcript,
            "char_count": len(transcript),
            "max_transcript_chars": maximum,
            "truncated": truncated,
            "next_start_ms": next_start_ms,
            "notice": notice,
        }
        text = transcript + (f"\n\n{notice}" if notice else "")
        return self._ok(structured, text)

    def _tool_get_transcript(self, arguments: dict[str, Any]) -> dict[str, Any]:
        parsed = self._parse_ref(arguments.get("ref"))
        start_ms = _optional_ms(arguments.get("start_ms"), "start_ms")
        end_ms = _optional_ms(arguments.get("end_ms"), "end_ms")
        if start_ms is not None and end_ms is not None and end_ms <= start_ms:
            raise ToolFailure("invalid_params", "end_ms must be greater than start_ms")
        output_format = arguments.get("format", "markdown")
        if output_format not in {"markdown", "text"}:
            raise ToolFailure("invalid_params", "format must be 'markdown' or 'text'")
        detail = self._get_recording_detail(parsed)
        return self._render_transcript(
            detail, parsed, start_ms=start_ms, end_ms=end_ms, output_format=output_format
        )

    def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        args = arguments if isinstance(arguments, dict) else {}
        if not self.mcp.enabled:
            return self._tool_error(
                "mcp_disabled",
                "MCP is disabled. Set mcp.enabled=true and list an authorized library in mcp.allowed_library_ids.",
            )
        try:
            if name == "list_libraries":
                return self._tool_list_libraries()
            if name == "search_recordings":
                return self._tool_search_recordings(args)
            if name == "get_recording":
                return self._tool_get_recording(args)
            if name == "get_transcript":
                return self._tool_get_transcript(args)
            return self._tool_error("unknown_tool", f"Unknown tool: {name}")
        except ToolFailure as error:
            return self._tool_error(error.code, str(error))
        except ApiUnavailable as error:
            return self._tool_error(
                "local_service_unavailable",
                str(error),
                hint="Start the PlugScribe app (for example: python3 -m plugscribe app --config <config.json>) and retry.",
            )
        except ApiResponseError as error:
            return self._tool_error("api_error", str(error))
        except Exception as error:  # never let a tool call kill the stdio loop
            _LOG.exception("unexpected MCP tool failure")
            return self._tool_error("internal_error", f"{type(error).__name__}: {error}")

    @staticmethod
    def _rpc_error(message_id: Any, code: int, message: str, data: Any = None) -> dict[str, Any]:
        error: dict[str, Any] = {"code": code, "message": message}
        if data is not None:
            error["data"] = data
        return {"jsonrpc": "2.0", "id": message_id, "error": error}

    def _handle_single(self, request: Any) -> dict[str, Any] | None:
        if not isinstance(request, dict) or request.get("jsonrpc") != "2.0":
            return self._rpc_error(request.get("id") if isinstance(request, dict) else None, -32600, "Invalid Request")
        has_id = "id" in request
        message_id = request.get("id")
        method = request.get("method")
        if not isinstance(method, str) or not method:
            return self._rpc_error(message_id, -32600, "Invalid Request") if has_id else None
        if method.startswith("notifications/"):
            return None
        if not has_id:
            return None
        params = request.get("params", {})
        if params is None:
            params = {}
        if not isinstance(params, dict):
            return self._rpc_error(message_id, -32602, "Invalid params")
        if method == "initialize":
            requested = params.get("protocolVersion")
            protocol = requested if requested in SUPPORTED_PROTOCOL_VERSIONS else SUPPORTED_PROTOCOL_VERSIONS[0]
            capabilities: dict[str, Any] = {"tools": {"listChanged": False}} if self.mcp.enabled else {}
            instructions = (
                "PlugScribe exposes a local, read-only recording library. "
                "Search first, then read only the transcript range you need. "
                "Every citation must include its ref and a permalink; when a match includes "
                "start_ms, use the matched_segments permalink with ?t=<seconds>."
            )
            return {
                "jsonrpc": "2.0",
                "id": message_id,
                "result": {
                    "protocolVersion": protocol,
                    "capabilities": capabilities,
                    "serverInfo": {"name": SERVER_NAME, "version": __version__},
                    "instructions": instructions,
                },
            }
        if method == "ping":
            return {"jsonrpc": "2.0", "id": message_id, "result": {}}
        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": message_id, "result": {"tools": self.tool_definitions()}}
        if method == "tools/call":
            name = params.get("name")
            arguments = params.get("arguments", {})
            if not isinstance(name, str) or not isinstance(arguments, dict):
                return self._rpc_error(message_id, -32602, "Invalid params")
            return {"jsonrpc": "2.0", "id": message_id, "result": self.call_tool(name, arguments)}
        return self._rpc_error(message_id, -32601, f"Method not found: {method}")

    def handle_request(self, request: Any) -> Any:
        if isinstance(request, list):
            if not request:
                return self._rpc_error(None, -32600, "Invalid Request")
            responses = [response for item in request if (response := self._handle_single(item)) is not None]
            return responses or None
        return self._handle_single(request)

    def serve(self, stdin: TextIO | None = None, stdout: TextIO | None = None) -> int:
        source = stdin or sys.stdin
        sink = stdout or sys.stdout
        for line in source:
            if not line.strip():
                continue
            try:
                request = json.loads(line)
            except json.JSONDecodeError:
                response: Any = self._rpc_error(None, -32700, "Parse error")
            else:
                try:
                    response = self.handle_request(request)
                except Exception as error:  # protocol boundary must never crash the loop
                    _LOG.exception("unexpected MCP protocol failure")
                    response = self._rpc_error(None, -32603, f"Internal error: {type(error).__name__}")
            if response is not None:
                sink.write(json.dumps(response, ensure_ascii=False, separators=(",", ":")) + "\n")
                sink.flush()
        return 0


def _build_argument_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="PlugScribe read-only MCP server (stdio)")
    parser.add_argument("--config", required=True, help="path to PlugScribe config.json")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_argument_parser().parse_args(argv)
    # MCP stdio is UTF-8 JSON-RPC. Windows pipes otherwise inherit a locale
    # codepage, which can fail on Chinese snippets and transcript text.
    for stream in (sys.stdin, sys.stdout):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            try:
                reconfigure(encoding="utf-8")
            except (OSError, ValueError):
                pass
    try:
        config = Config.load(args.config)
        if not config.mcp.enabled:
            raise McpStartupError(
                "MCP is disabled in config.json; set mcp.enabled=true and add an authorized "
                "library_id to mcp.allowed_library_ids."
            )
        local_library_id = read_local_library_id(config.app_data_dir)
    except (OSError, ValueError, McpStartupError) as error:
        print(f"PlugScribe MCP startup error: {error}", file=sys.stderr)
        return 2
    server = McpServer(config, local_library_id=local_library_id)
    try:
        return server.serve()
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())

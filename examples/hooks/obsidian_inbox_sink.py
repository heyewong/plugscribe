#!/usr/bin/env python3
"""Turn a PlugScribe ``transcription.completed`` event into an Obsidian card.

Reads one event JSON object from stdin, fetches the recording's read-only DTO
from ``api_base_url`` and writes a Markdown card into ``--vault-inbox``.
Only Python standard-library modules are used.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote


DEFAULT_AUTHOR = "PlugScribe"
FRONTMATTER_RE = re.compile(r"\A---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|$)", re.S)


def _now_iso() -> str:
    return datetime.now().astimezone().replace(microsecond=0).isoformat(timespec="seconds")


def _parse_datetime(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


def _yaml_string(value: Any) -> str:
    return json.dumps(str(value), ensure_ascii=False)


def _frontmatter_text(text: str) -> str | None:
    match = FRONTMATTER_RE.match(text)
    return match.group(1) if match else None


def _frontmatter_value(frontmatter: str, key: str) -> str | None:
    match = re.search(rf"^{re.escape(key)}:[ \t]*(.*)$", frontmatter, re.M)
    if not match:
        return None
    raw = match.group(1).strip()
    if raw in {"", "null", "~"}:
        return None
    if raw.startswith('"'):
        try:
            value = json.loads(raw)
            return str(value) if value is not None else None
        except ValueError:
            pass
    if raw.startswith("'") and raw.endswith("'") and len(raw) >= 2:
        return raw[1:-1].replace("''", "'")
    return raw


def _replace_frontmatter_value(text: str, key: str, value: str) -> str:
    match = FRONTMATTER_RE.match(text)
    if match is None:
        return text
    frontmatter = match.group(1)
    lines = frontmatter.splitlines()
    replaced = False
    for index, line in enumerate(lines):
        if line.startswith(f"{key}:"):
            lines[index] = f"{key}: {value}"
            replaced = True
            break
    if not replaced:
        lines.append(f"{key}: {value}")
    new_frontmatter = "\n".join(lines)
    return text[: match.start(1)] + new_frontmatter + text[match.end(1) :]


def _existing_source_refs(inbox: Path) -> dict[str, list[Path]]:
    found: dict[str, list[Path]] = {}
    if not inbox.is_dir():
        return found
    for path in sorted(inbox.rglob("*.md")):
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        frontmatter = _frontmatter_text(text)
        if frontmatter is None:
            continue
        source_ref = _frontmatter_value(frontmatter, "source_ref")
        if source_ref:
            found.setdefault(source_ref, []).append(path)
    return found


def _uid_for_ref(ref: str) -> str:
    return "n_" + hashlib.sha256(ref.encode("utf-8")).hexdigest()[:12]


def _clock(seconds: Any) -> str:
    try:
        total = max(0, int(float(seconds)))
    except (TypeError, ValueError):
        total = 0
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def _speaker_name(speaker: Any, names: dict[str, Any]) -> str:
    if speaker is None:
        return ""
    named = names.get(str(speaker))
    if isinstance(named, str) and named.strip():
        return named.strip()
    text = str(speaker).strip()
    match = re.match(r"^(?:speaker[_ -]?|s)(\d+)$", text, re.IGNORECASE)
    if match:
        return f"说话人 {match.group(1)}"
    return text


def _duration_text(seconds: Any) -> str:
    try:
        total = max(0, int(round(float(seconds))))
    except (TypeError, ValueError):
        return "（录音时长未知）"
    minutes, secs = divmod(total, 60)
    return f"（录音 {minutes} 分 {secs} 秒）"


def _meeting_date(recorded: datetime | None, now: datetime, duration_seconds: Any) -> str:
    value = recorded or now
    return value.strftime("%Y-%m-%d %H:%M") + _duration_text(duration_seconds)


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


def _transcript_section(detail: dict[str, Any]) -> str:
    preview = detail.get("preview")
    preview = preview if isinstance(preview, dict) else {}
    segments = preview.get("transcript_segments")
    segments = segments if isinstance(segments, list) else []
    names = preview.get("speaker_names")
    names = names if isinstance(names, dict) else {}
    lines: list[str] = []
    for segment in segments:
        if not isinstance(segment, dict):
            continue
        text = str(segment.get("text") or "").strip()
        if not text:
            continue
        speaker = _speaker_name(segment.get("speaker"), names)
        prefix = f"[{_clock(segment.get('start', 0))}]"
        if speaker:
            prefix += f" **{speaker}**"
        lines.append(f"- {prefix}：{text}")
    if lines:
        return "\n".join(lines) + "\n"
    transcript = preview.get("text") or detail.get("transcript_preview") or ""
    return str(transcript).strip() + "\n" if str(transcript).strip() else "（无逐字稿内容）\n"


def _source_description(detail: dict[str, Any]) -> str:
    preview = detail.get("preview")
    processing = preview.get("processing") if isinstance(preview, dict) else None
    processing = processing if isinstance(processing, dict) else {}
    engine = str(processing.get("engine") or processing.get("provider") or "local").strip()
    model = str(processing.get("model") or "").strip()
    return f"plugscribe {engine} transcription" + (f" ({model})" if model else "")


def _safe_filename_part(value: str, *, fallback: str) -> str:
    safe = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "-", value)
    safe = re.sub(r"\s+", " ", safe).strip(" .")
    return safe[:80] or fallback


def _card_filename(uid: str, title: str) -> str:
    return f"{uid} {_safe_filename_part(title, fallback='录音')}.md"


def _write_new(inbox: Path, uid: str, title: str, text: str) -> Path:
    inbox.mkdir(parents=True, exist_ok=True)
    name = _card_filename(uid, title)
    candidate = inbox / name
    stem, suffix = candidate.stem, candidate.suffix
    for index in range(1, 1000):
        if index > 1:
            candidate = inbox / f"{stem} ({index}){suffix}"
        try:
            with candidate.open("x", encoding="utf-8") as handle:
                handle.write(text)
            return candidate
        except FileExistsError:
            continue
    raise OSError("找不到可用的目标文件名")


def _fetch_detail(api_base_url: str, library_id: str, recording_key: str, timeout: float) -> dict[str, Any]:
    url = (
        f"{api_base_url.rstrip('/')}/api/v1/libraries/"
        f"{quote(library_id, safe='')}/recordings/{quote(recording_key, safe='')}"
    )
    with urllib.request.urlopen(url, timeout=timeout) as response:
        payload = json.loads(response.read().decode("utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("读接口返回的不是 JSON 对象")
    return payload


def _build_card(
    event: dict[str, Any],
    detail: dict[str, Any],
    *,
    author: str,
    now: datetime,
) -> tuple[str, str, str]:
    data = event.get("data") if isinstance(event.get("data"), dict) else {}
    ref = str(data.get("ref") or "")
    library_id = str(data.get("library_id") or "")
    recording_key = str(data.get("recording_key") or "")
    if "ref" in detail and str(detail["ref"]) != ref:
        raise ValueError("读接口返回的 ref 与事件不一致")
    if "library_id" in detail and str(detail["library_id"]) != library_id:
        raise ValueError("读接口返回的 library_id 与事件不一致")
    if "recording_key" in detail and str(detail["recording_key"]) != recording_key:
        raise ValueError("读接口返回的 recording_key 与事件不一致")
    permalink = str(detail.get("permalink") or data.get("permalink") or "")
    if not permalink.startswith("http://plugscribe.internal/"):
        permalink = f"http://plugscribe.internal/v/{library_id}/r/{recording_key}"
    title_value = detail.get("topic_title")
    if not isinstance(title_value, str) or not title_value.strip():
        raw_title = detail.get("title")
        if isinstance(raw_title, str):
            title_value = raw_title
        elif isinstance(raw_title, dict):
            title_value = raw_title.get("title")
    title = str(title_value or "").strip() or "未命名录音"
    transcript_revision = (
        detail.get("transcript_revision")
        or detail.get("transcript_hash")
        or data.get("transcript_revision")
    )
    recorded = _parse_datetime(detail.get("recorded_at"))
    now_iso = now.isoformat(timespec="seconds")
    uid = _uid_for_ref(ref)
    record_id = "TRN-" + (recorded or now).strftime("%Y%m%dT%H%M")
    source_permalink = permalink

    frontmatter = [
        "---",
        f"uid: {_yaml_string(uid)}",
        f"id: {record_id}",
        "type:",
        '  - "[[Transcription]]"',
        f"title: {_yaml_string(title)}",
        f"created: {_yaml_string(now_iso)}",
        f"updated: {_yaml_string(now_iso)}",
        f"meeting_date: {_meeting_date(recorded, now, detail.get('duration_seconds'))}",
        f"source_ref: {_yaml_string(ref)}",
        f"source_permalink: {_yaml_string(source_permalink)}",
        f"transcript_revision: {_yaml_string(transcript_revision) if transcript_revision else 'null'}",
        f"source: {_source_description(detail)}",
        "aliases: []",
        "tags: [domain/录音转写]",
        "immutable: true",
        f"author: {_yaml_string(author)}",
        "provenance: 自动转写；说话人标签为 ASR 自动标注",
        "---",
        "",
    ]
    body = [
        "> [!info] 原始录音溯源",
        f"> [《{title}》 — PlugScribe]({permalink})",
        "",
    ]
    summary = _summary_from_detail(detail)
    if summary:
        body.extend(["## 摘要", "", summary, ""])
    body.extend(["## 逐字稿", "", _transcript_section(detail).rstrip(), ""])
    return "\n".join(frontmatter + body), uid, title


def _read_event() -> dict[str, Any]:
    raw = sys.stdin.read()
    if not raw.strip():
        raise ValueError("stdin 没有事件 JSON")
    event = json.loads(raw)
    if not isinstance(event, dict) or event.get("event") != "transcription.completed":
        raise ValueError("只支持 transcription.completed 事件")
    data = event.get("data")
    if not isinstance(data, dict) or not data.get("ref") or not data.get("library_id") or not data.get("recording_key"):
        raise ValueError("事件缺少 data.ref / library_id / recording_key")
    return event


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="PlugScribe transcription.completed → Obsidian inbox card")
    parser.add_argument("--vault-inbox", required=True, type=Path)
    parser.add_argument("--author", default=DEFAULT_AUTHOR)
    parser.add_argument("--api-timeout", type=float, default=10.0)
    parser.add_argument("--api-base-url", default=None, help="仅调试：覆盖事件里的 api_base_url")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--force-overwrite", action="store_true", help="显式覆盖已存在的 source_ref 卡片")
    mode.add_argument(
        "--update-transcript",
        action="store_true",
        help="仅当 transcript_revision 变化时更新版本标记，不改正文",
    )
    args = parser.parse_args(argv)

    try:
        event = _read_event()
        data = event["data"]
        ref = str(data["ref"])
        existing = _existing_source_refs(args.vault_inbox).get(ref, [])
        if existing and not args.force_overwrite:
            if not args.update_transcript:
                print("skip: already exists")
                return 0
            detail = _fetch_detail(
                args.api_base_url or str(event.get("api_base_url") or ""),
                str(data["library_id"]),
                str(data["recording_key"]),
                args.api_timeout,
            )
            old_text = existing[0].read_text(encoding="utf-8")
            frontmatter = _frontmatter_text(old_text) or ""
            old_revision = _frontmatter_value(frontmatter, "transcript_revision")
            new_revision = (
                detail.get("transcript_revision")
                or detail.get("transcript_hash")
                or data.get("transcript_revision")
            )
            if old_revision == new_revision:
                print("skip: already exists")
                return 0
            updated = _replace_frontmatter_value(
                old_text, "transcript_revision",
                _yaml_string(new_revision) if new_revision else "null",
            )
            updated = _replace_frontmatter_value(updated, "updated", _yaml_string(_now_iso()))
            existing[0].write_text(updated, encoding="utf-8")
            print(f"updated: {existing[0]}")
            return 0
        detail = _fetch_detail(
            args.api_base_url or str(event.get("api_base_url") or ""),
            str(data["library_id"]),
            str(data["recording_key"]),
            args.api_timeout,
        )
        card, uid, title = _build_card(
            event, detail, author=args.author, now=datetime.now().astimezone().replace(microsecond=0)
        )
        if existing and args.force_overwrite:
            existing[0].write_text(card, encoding="utf-8")
            print(f"wrote: {existing[0]}")
            return 0
        path = _write_new(args.vault_inbox, uid, title, card)
        print(f"wrote: {path}")
        return 0
    except (OSError, ValueError, KeyError, urllib.error.URLError, json.JSONDecodeError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

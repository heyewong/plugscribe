from __future__ import annotations

import hashlib
import json
import uuid
from pathlib import Path
from typing import Any

from .util import atomic_copy_verified, atomic_write_json, atomic_write_text, file_hash


def format_timestamp(seconds: float) -> str:
    total = max(0, int(seconds))
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


class ExportError(RuntimeError):
    pass


class Exporter:
    def __init__(self, output_root: Path):
        self.output_root = output_root

    def _read_existing_hash(self, directory: Path) -> str | None:
        result_path = directory / "transcript.json"
        try:
            with result_path.open("r", encoding="utf-8") as handle:
                payload = json.load(handle)
            return payload.get("content_hash") if isinstance(payload, dict) else None
        except (OSError, json.JSONDecodeError):
            return None

    def _directory_for(self, task: Any) -> Path:
        imported_at = str(task["imported_at"] or task["discovered_at"])[:10]
        content_hash = str(task["content_hash"])
        base = self.output_root / f"{imported_at}_{content_hash[:12]}"
        if not base.exists() or self._read_existing_hash(base) in (None, content_hash):
            return base
        for length in (16, 24, 32, 64):
            candidate = self.output_root / f"{imported_at}_{content_hash[:length]}"
            if not candidate.exists() or self._read_existing_hash(candidate) in (None, content_hash):
                return candidate
        counter = 2
        while True:
            candidate = self.output_root / f"{imported_at}_{content_hash[:12]}-{counter}"
            if not candidate.exists() or self._read_existing_hash(candidate) in (None, content_hash):
                return candidate
            counter += 1

    @staticmethod
    def _markdown(task: Any, transcript: dict[str, Any], audio_name: str) -> str:
        lines = [
            f"# {Path(task['original_filename']).stem}",
            "",
            f"- 原始文件：`{task['original_filename']}`",
            f"- 来源修改时间：{task['source_mtime']}",
            f"- 导入时间：{task['imported_at']}",
            f"- 内容 ID：`{task['content_hash']}`",
            f"- 本地音频：[original]({audio_name})",
            "",
            "## 逐字稿",
            "",
        ]
        segments = transcript.get("segments") or []
        if not segments or not str(transcript.get("text") or "").strip():
            lines.append("> 未识别到有效语音。")
        else:
            for segment in segments:
                lines.append(f"[{format_timestamp(float(segment.get('start', 0)))}] {str(segment.get('text', '')).strip()}")
        lines.append("")
        return "\n".join(lines)

    def export(self, task: Any, transcript: dict[str, Any]) -> dict[str, str]:
        try:
            directory = Path(task["output_dir"]) if task["output_dir"] else self._directory_for(task)
            directory.mkdir(parents=True, exist_ok=True)
            audio_suffix = Path(task["original_filename"]).suffix.lower() or ".audio"
            audio_path = directory / f"original{audio_suffix}"
            imported_path = Path(task["imported_path"])
            if audio_path.exists():
                if file_hash(audio_path) != task["content_hash"]:
                    raise ExportError(f"输出目录中的 {audio_path.name} 内容与录音不一致")
            else:
                atomic_copy_verified(imported_path, audio_path, task["content_hash"])

            transcript_path = directory / "transcript.json"
            atomic_write_json(transcript_path, transcript)
            generated_markdown = self._markdown(task, transcript, audio_path.name)
            markdown_path = Path(task["markdown_path"]) if task["markdown_path"] else directory / "transcript.md"
            if markdown_path.exists():
                existing_hash = file_hash(markdown_path)
                expected_hash = task["markdown_hash"]
                if expected_hash and existing_hash == expected_hash:
                    atomic_write_text(markdown_path, generated_markdown)
                elif existing_hash == hashlib.sha256(generated_markdown.encode("utf-8")).hexdigest():
                    pass
                else:
                    markdown_path = directory / f"transcript-{uuid.uuid4().hex[:8]}.md"
                    atomic_write_text(markdown_path, generated_markdown)
            else:
                atomic_write_text(markdown_path, generated_markdown)
            return {
                "output_dir": str(directory),
                "transcript_path": str(transcript_path),
                "transcript_hash": file_hash(transcript_path),
                "markdown_path": str(markdown_path),
                "markdown_hash": file_hash(markdown_path),
            }
        except ExportError:
            raise
        except (OSError, ValueError, json.JSONDecodeError) as error:
            raise ExportError(f"导出失败：{error}") from error

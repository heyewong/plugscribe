from __future__ import annotations

import hashlib
import json
import uuid
from pathlib import Path
from typing import Any

from .references import format_recording_ref
from .util import atomic_copy_verified, atomic_write_json, atomic_write_text, file_hash


def format_timestamp(seconds: float) -> str:
    total = max(0, int(seconds))
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def format_srt_timestamp(seconds: float) -> str:
    total_ms = max(0, int(round(float(seconds) * 1000)))
    total_seconds, milliseconds = divmod(total_ms, 1000)
    hours, remainder = divmod(total_seconds, 3600)
    minutes, secs = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{milliseconds:03d}"


_LABELS = {
    "zh": {
        "source_file": "原始文件",
        "engine": "转录工具",
        "local_audio": "本地音频",
        "transcript": "逐字稿",
        "no_speech": "> 未识别到有效语音。",
        "speaker": "说话人",
        "export_failed": "导出失败",
    },
    "en": {
        "source_file": "Source file",
        "engine": "Engine",
        "local_audio": "Local audio",
        "transcript": "Transcript",
        "no_speech": "> No speech detected.",
        "speaker": "Speaker",
        "export_failed": "Export failed",
    },
}


def _labels(language: str) -> dict[str, str]:
    return _LABELS["en" if str(language).lower().startswith("en") else "zh"]


def speaker_label(value: Any, language: str = "zh") -> str:
    label = str(value).strip()
    if not label:
        return ""
    if label.lower().startswith("speaker") or label.startswith("说话人"):
        return label
    return f"{_labels(language)['speaker']} {label}"


class ExportError(RuntimeError):
    pass


class Exporter:
    def __init__(
        self,
        output_root: Path,
        *,
        formats: set[str] | frozenset[str] | None = None,
        include_timestamps: bool = True,
        include_speakers: bool = True,
        language: str = "zh",
        library_id: str | None = None,
    ):
        self.output_root = output_root
        self.formats = frozenset(formats or {"markdown"})
        self.include_timestamps = include_timestamps
        self.include_speakers = include_speakers
        self.language = language
        self.library_id = library_id
        self.labels = _labels(language)

    def set_language(self, language: str) -> None:
        self.language = language
        self.labels = _labels(language)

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

    def _segment_line(self, segment: dict[str, Any], *, timestamp: bool | None = None, names: dict | None = None) -> str:
        parts: list[str] = []
        use_timestamp = self.include_timestamps if timestamp is None else timestamp
        if use_timestamp:
            parts.append(f"[{format_timestamp(float(segment.get('start', 0)))}]")
        if self.include_speakers and segment.get("speaker") is not None:
            parts.append((names or {}).get(str(segment["speaker"])) or speaker_label(segment["speaker"], self.language))
        parts.append(str(segment.get("text", "")).strip())
        return " ".join(part for part in parts if part)

    def _markdown(self, task: Any, transcript: dict[str, Any], audio_name: str) -> str:
        lines = []
        if self.library_id:
            try:
                lines.extend([
                    "---",
                    f"source_ref: {format_recording_ref(self.library_id, str(task['content_hash']))}",
                    "---",
                    "",
                ])
            except ValueError:
                pass
        lines += [
            f"# {Path(task['original_filename']).stem}",
            "",
            f"- {self.labels['source_file']}: `{task['original_filename']}`",
            f"- {self.labels['engine']}: {transcript.get('processing', {}).get('engine', 'PlugScribe')}",
            f"- {self.labels['local_audio']}: [original]({audio_name})",
            "",
            f"## {self.labels['transcript']}",
            "",
        ]
        segments = transcript.get("segments") or []
        if not segments or not str(transcript.get("text") or "").strip():
            lines.append(self.labels["no_speech"])
        else:
            for segment in segments:
                lines.append(self._segment_line(segment, names=transcript.get("speaker_names")))
        lines.append("")
        return "\n".join(lines)

    def _text(self, transcript: dict[str, Any]) -> str:
        segments = transcript.get("segments") or []
        if segments:
            return "\n".join(self._segment_line(segment, names=transcript.get("speaker_names")) for segment in segments if str(segment.get("text", "")).strip()) + "\n"
        return str(transcript.get("text") or "").strip() + "\n"

    def _srt(self, transcript: dict[str, Any]) -> str:
        segments = transcript.get("segments") or []
        if not segments and str(transcript.get("text") or "").strip():
            segments = [{"start": 0, "end": 0, "text": transcript["text"]}]
        blocks: list[str] = []
        for index, segment in enumerate(segments, 1):
            text = self._segment_line(segment, timestamp=False, names=transcript.get("speaker_names"))
            if not text:
                continue
            blocks.append(
                f"{index}\n{format_srt_timestamp(float(segment.get('start', 0)))} --> "
                f"{format_srt_timestamp(float(segment.get('end', segment.get('start', 0))))}\n{text}"
            )
        return "\n\n".join(blocks) + ("\n" if blocks else "")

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

            return self.rewrite(task, transcript, directory=directory, audio_name=audio_path.name)
        except ExportError:
            raise
        except (OSError, ValueError, json.JSONDecodeError) as error:
            raise ExportError(f"{self.labels['export_failed']}: {error}") from error

    def rewrite(self, task: Any, transcript: dict[str, Any], *, directory: Path | None = None, audio_name: str | None = None) -> dict[str, str]:
        """Rewrite generated transcripts without reading or copying the audio."""
        directory = directory or Path(task["output_dir"])
        audio_name = audio_name or ("original" + (Path(task["original_filename"]).suffix.lower() or ".audio"))
        try:
            transcript_path = directory / "transcript.json"
            atomic_write_json(transcript_path, transcript)
            exported = {
                "output_dir": str(directory),
                "transcript_path": str(transcript_path),
                "transcript_hash": file_hash(transcript_path),
            }
            if "markdown" in self.formats:
                generated_markdown = self._markdown(task, transcript, audio_name)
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
                exported.update({"markdown_path": str(markdown_path), "markdown_hash": file_hash(markdown_path)})
            if "txt" in self.formats:
                txt_path = directory / "transcript.txt"
                atomic_write_text(txt_path, self._text(transcript))
                exported.update({"txt_path": str(txt_path), "txt_hash": file_hash(txt_path)})
            if "srt" in self.formats:
                srt_path = directory / "transcript.srt"
                atomic_write_text(srt_path, self._srt(transcript))
                exported.update({"srt_path": str(srt_path), "srt_hash": file_hash(srt_path)})
            return exported
        except (OSError, ValueError, json.JSONDecodeError) as error:
            raise ExportError(f"{self.labels['export_failed']}: {error}") from error

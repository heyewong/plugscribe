from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class Segment:
    start: float
    end: float
    text: str


@dataclass(frozen=True)
class Transcript:
    text: str
    segments: tuple[Segment, ...]
    language: str
    engine: str
    model: str

    @property
    def has_speech(self) -> bool:
        return bool(self.text.strip() and self.segments)

    def to_dict(self, *, task_id: str, content_hash: str, source_filename: str) -> dict[str, Any]:
        return {
            "schema_version": 1,
            "task_id": task_id,
            "content_hash": content_hash,
            "source_filename": source_filename,
            "text": self.text,
            "segments": [
                {"start": segment.start, "end": segment.end, "text": segment.text}
                for segment in self.segments
            ],
            "processing": {
                "engine": self.engine,
                "model": self.model,
                "language": self.language,
            },
        }


class TranscriptionError(RuntimeError):
    pass


def _parse_timestamp(value: Any, *, milliseconds: bool = False) -> float | None:
    if isinstance(value, (int, float)):
        return float(value) / 1000 if milliseconds else float(value)
    if not isinstance(value, str):
        return None
    value = value.strip().replace(",", ".")
    try:
        parts = value.split(":")
        if len(parts) == 3:
            hours, minutes, seconds = parts
            return int(hours) * 3600 + int(minutes) * 60 + float(seconds)
        return float(value)
    except ValueError:
        return None


def _segments_from_json(payload: dict[str, Any]) -> tuple[Segment, ...]:
    raw_segments = payload.get("segments") or payload.get("transcription") or []
    normalized: list[Segment] = []
    for raw in raw_segments:
        if not isinstance(raw, dict):
            continue
        timestamps = raw.get("timestamps") or {}
        offsets = raw.get("offsets") or {}
        if "start" in raw or "start_time" in raw:
            start = _parse_timestamp(raw.get("start", raw.get("start_time")))
        elif "from" in timestamps:
            start = _parse_timestamp(timestamps["from"])
        else:
            start = _parse_timestamp(offsets.get("from"), milliseconds=True)
        if "end" in raw or "end_time" in raw:
            end = _parse_timestamp(raw.get("end", raw.get("end_time")))
        elif "to" in timestamps:
            end = _parse_timestamp(timestamps["to"])
        else:
            end = _parse_timestamp(offsets.get("to"), milliseconds=True)
        text = str(raw.get("text", "")).strip()
        if start is None:
            start = 0.0 if not normalized else normalized[-1].end
        if end is None:
            end = start
        if text:
            normalized.append(Segment(max(0.0, start), max(start, end), text))
    return tuple(normalized)


def transcript_from_engine_json(
    payload: dict[str, Any], *, language: str, engine: str, model: str
) -> Transcript:
    segments = _segments_from_json(payload)
    text = "\n".join(segment.text for segment in segments).strip()
    if not text and isinstance(payload.get("text"), str):
        text = payload["text"].strip()
    result = payload.get("result")
    result_language = result.get("language") if isinstance(result, dict) else None
    detected_language = payload.get("language") or result_language or language
    return Transcript(text=text, segments=segments, language=str(detected_language), engine=engine, model=model)


class WhisperCppTranscriber:
    def __init__(self, whisper_cli: str, ffmpeg: str, model_path: Path, language: str, threads: int = 4):
        self.whisper_cli = whisper_cli
        self.ffmpeg = ffmpeg
        self.model_path = model_path
        self.language = language
        self.threads = threads

    def transcribe(self, audio_path: Path, *, task_id: str, content_hash: str, source_filename: str) -> dict[str, Any]:
        if not self.model_path.is_file():
            raise TranscriptionError(f"转录模型不存在：{self.model_path}")
        whisper_executable = shutil.which(self.whisper_cli) if not Path(self.whisper_cli).is_file() else self.whisper_cli
        ffmpeg_executable = shutil.which(self.ffmpeg) if not Path(self.ffmpeg).is_file() else self.ffmpeg
        if not whisper_executable:
            raise TranscriptionError(f"找不到 whisper-cli：{self.whisper_cli}")
        if not ffmpeg_executable:
            raise TranscriptionError(f"找不到 FFmpeg：{self.ffmpeg}")

        with tempfile.TemporaryDirectory(prefix="plugscribe-transcribe-") as temporary_dir:
            temporary = Path(temporary_dir)
            wav_path = temporary / "audio.wav"
            try:
                decode = subprocess.run(
                    [
                        ffmpeg_executable,
                        "-v",
                        "error",
                        "-nostdin",
                        "-y",
                        "-i",
                        str(audio_path),
                        "-ac",
                        "1",
                        "-ar",
                        "16000",
                        "-f",
                        "wav",
                        str(wav_path),
                    ],
                    capture_output=True,
                    text=True,
                    check=False,
                )
            except OSError as error:
                raise TranscriptionError(f"无法启动 FFmpeg：{error}") from error
            if decode.returncode != 0 or not wav_path.is_file():
                detail = (decode.stderr or decode.stdout).strip()[-1200:]
                raise TranscriptionError(f"音频解码失败：{detail or 'FFmpeg 未生成 WAV 文件'}")

            output_base = temporary / "result"
            command = [
                whisper_executable,
                "-m",
                str(self.model_path),
                "-l",
                self.language,
                "-t",
                str(self.threads),
                "-ojf",
                "-np",
                "-of",
                str(output_base),
                str(wav_path),
            ]
            try:
                result = subprocess.run(command, capture_output=True, text=True, check=False)
            except OSError as error:
                raise TranscriptionError(f"无法启动 whisper-cli：{error}") from error
            json_path = output_base.with_suffix(".json")
            if result.returncode != 0 or not json_path.is_file():
                detail = (result.stderr or result.stdout).strip()[-1600:]
                raise TranscriptionError(f"whisper-cli 转录失败（退出码 {result.returncode}）：{detail or '没有结果文件'}")
            try:
                with json_path.open("r", encoding="utf-8") as handle:
                    payload = json.load(handle)
            except (OSError, json.JSONDecodeError) as error:
                raise TranscriptionError(f"转录结果 JSON 无法读取：{error}") from error
            if not isinstance(payload, dict):
                raise TranscriptionError("转录引擎返回的 JSON 不是对象")
            return transcript_from_engine_json(
                payload,
                language=self.language,
                engine="whisper.cpp",
                model=str(self.model_path),
            ).to_dict(task_id=task_id, content_hash=content_hash, source_filename=source_filename)

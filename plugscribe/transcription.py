from __future__ import annotations

import json
import hashlib
from difflib import SequenceMatcher
import shutil
import subprocess
import tempfile
import time
import uuid
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import Request, urlopen

from .config import Config, STT_HUB_MODEL_ALIASES, validate_minimax_endpoint
from .chunking import prepare_audio_chunks
from .credentials import CredentialStore
from .util import atomic_write_json, file_hash


class TranscriptionProvider(Protocol):
    def transcribe(self, audio_path: Path, *, task_id: str, content_hash: str, source_filename: str) -> dict[str, Any]:
        """Return PlugScribe's canonical transcript payload."""


@dataclass(frozen=True)
class Segment:
    start: float
    end: float
    text: str
    speaker: str | None = None
    provider_speaker: str | None = None
    speaker_chunk: int | None = None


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
                {
                    "start": segment.start,
                    "end": segment.end,
                    "text": segment.text,
                    **({"speaker": segment.speaker} if segment.speaker is not None else {}),
                    **({"provider_speaker": segment.provider_speaker, "speaker_chunk": segment.speaker_chunk}
                       if segment.provider_speaker is not None else {}),
                }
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


STT_HUB_JOB_TIMEOUT_SECONDS = 900
STT_HUB_JOB_POLL_INITIAL_SECONDS = 1.0
STT_HUB_JOB_POLL_MAX_SECONDS = 5.0


def _normalised_segment_text(value: str) -> str:
    return "".join(str(value).lower().split())


def _merge_duplicate_text(previous: Segment, current: Segment, match: Any | None = None) -> str:
    """Keep the unique prefix/suffix when an overlap is only partly repeated."""
    previous_text = _normalised_segment_text(previous.text)
    current_text = _normalised_segment_text(current.text)
    if previous_text in current_text:
        return current.text
    if current_text in previous_text:
        return previous.text
    match = match or SequenceMatcher(None, previous_text, current_text, autojunk=False).find_longest_match(
        0, len(previous_text), 0, len(current_text)
    )
    if match.size >= 8:
        # Chunk boundaries normally cut through an utterance.  The previous
        # response contains the prefix and the current response contains the
        # suffix, while their common text can begin slightly inside either
        # response because the API's sentence boundaries are not identical.
        if match.a + match.size >= len(previous_text) - 2 and match.b <= 2:
            return previous_text + current_text[match.b + match.size:]
        if match.b + match.size >= len(current_text) - 2 and match.a <= 2:
            return current_text + previous_text[match.a + match.size:]
    return previous.text if len(previous_text) >= len(current_text) else current.text


def _merge_overlap_duplicates(
    segments: list[Segment], *, max_overlap_seconds: float | None = None
) -> list[Segment]:
    """Remove exact/partial repeats caused by overlapping API windows."""
    merged: list[Segment] = []
    for segment in sorted(segments, key=lambda item: (item.start, item.end)):
        if not merged:
            merged.append(segment)
            continue
        previous = merged[-1]
        overlap = previous.end - segment.start
        if max_overlap_seconds is not None and overlap > max_overlap_seconds:
            merged.append(segment)
            continue
        previous_text = _normalised_segment_text(previous.text)
        current_text = _normalised_segment_text(segment.text)
        common = SequenceMatcher(None, previous_text, current_text, autojunk=False).find_longest_match(
            0, len(previous_text), 0, len(current_text)
        )
        duplicate = overlap > 0 and (
            previous_text == current_text
            or (len(previous_text) >= 8 and previous_text in current_text)
            or (len(current_text) >= 8 and current_text in previous_text)
            or common.size >= 8
        )
        if duplicate:
            merged[-1] = Segment(
                min(previous.start, segment.start),
                max(previous.end, segment.end),
                _merge_duplicate_text(previous, segment, common),
                speaker=previous.speaker or segment.speaker,
                provider_speaker=previous.provider_speaker or segment.provider_speaker,
                speaker_chunk=previous.speaker_chunk if previous.provider_speaker is not None else segment.speaker_chunk,
            )
            continue
        merged.append(segment)
    return merged


def _align_chunk_speakers(
    segments: list[Segment],
    previous_segments: list[Segment],
) -> list[Segment]:
    """Align only repeated speech; proximity and equal label names are not identity.

    Examine the entire shared audio window, including both sides of a turn.
    Unanchored or conflicting labels remain unknown. Provider labels are kept
    separately by the adapter so callers can inspect the unresolved chunk.
    """
    if not previous_segments:
        return segments
    scores: dict[str, dict[str, float]] = {}
    for current in segments:
        if current.speaker is None:
            continue
        votes = scores.setdefault(current.speaker, {})
        current_text = _normalised_segment_text(current.text)
        for previous in previous_segments:
            if previous.speaker is None:
                continue
            overlap = min(current.end, previous.end) - max(current.start, previous.start)
            if overlap <= 0:
                continue
            previous_text = _normalised_segment_text(previous.text)
            common = SequenceMatcher(None, previous_text, current_text, autojunk=False).find_longest_match(
                0, len(previous_text), 0, len(current_text))
            # Timestamps alone confuse simultaneous speakers. Short interjections
            # are also poor identity anchors, even when both requests say “嗯”.
            repeated = (len(current_text) >= 4 and len(previous_text) >= 4
                        and (current_text == previous_text or common.size >= 8))
            if repeated:
                votes[previous.speaker] = votes.get(previous.speaker, 0.0) + overlap

    mapping: dict[str, str] = {}
    for local, votes in scores.items():
        ranked = sorted(votes, key=votes.get, reverse=True)
        if not ranked or votes[ranked[0]] < 0.25:
            continue
        # A local ID matching two identities is not a safe mapping.
        if len(ranked) > 1 and votes[ranked[1]] >= votes[ranked[0]] * 0.25:
            continue
        mapping[local] = ranked[0]
    # Two local IDs claiming the same global person can be provider splitting
    # or a bad anchor. Do not resolve this by assigning the runner-up identity.
    collisions = {known for known in mapping.values() if list(mapping.values()).count(known) > 1}
    mapping = {local: known for local, known in mapping.items() if known not in collisions}
    return [replace(segment, speaker=mapping.get(segment.speaker)) for segment in segments]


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
        raw_speaker = raw.get("speaker", raw.get("speaker_id", raw.get("speaker_label")))
        speaker = str(raw_speaker).strip() if raw_speaker is not None and str(raw_speaker).strip() else None
        if start is None:
            start = 0.0 if not normalized else normalized[-1].end
        if end is None:
            end = start
        if text:
            normalized.append(Segment(max(0.0, start), max(start, end), text, speaker=speaker))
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
    def __init__(self, whisper_cli: str, ffmpeg: str, model_path: Path, language: str, threads: int = 4,
                 *, skip_silence: bool = True, silence_skip_threshold_db: float = -35.0,
                 silence_skip_min_seconds: float = 5.0):
        self.whisper_cli = whisper_cli
        self.ffmpeg = ffmpeg
        self.model_path = model_path
        self.language = language
        self.threads = threads
        self.audio_options = dict(skip_silence=skip_silence,
                                  silence_skip_threshold_db=silence_skip_threshold_db,
                                  silence_skip_min_seconds=silence_skip_min_seconds)

    def transcribe(self, audio_path: Path, *, task_id: str, content_hash: str, source_filename: str) -> dict[str, Any]:
        with tempfile.TemporaryDirectory(prefix="plugscribe-local-chunks-") as directory:
            try:
                chunks, statistics = prepare_audio_chunks(audio_path, Path(directory), self.ffmpeg,
                                                          **self.audio_options)
            except (RuntimeError, OSError) as error:
                raise TranscriptionError(str(error)) from error
            segments: list[Segment] = []
            for chunk, offset in chunks:
                transcript = self._transcribe_chunk(chunk)
                segments.extend(Segment(segment.start + offset, segment.end + offset,
                                        segment.text, segment.speaker) for segment in transcript.segments)
            segments = _merge_overlap_duplicates(segments)
            result = Transcript("\n".join(segment.text for segment in segments).strip(), tuple(segments),
                                self.language, "whisper.cpp", str(self.model_path)).to_dict(
                                    task_id=task_id, content_hash=content_hash, source_filename=source_filename)
            result["processing"].update(statistics, chunks=len(chunks))
            return result

    def _transcribe_chunk(self, audio_path: Path) -> Transcript:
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
                # The bundled static arm64 runtime must work on Macs without
                # a usable Metal allocation (and on large-memory-pressure
                # machines). CPU mode is slower but deterministic and avoids
                # ggml backend buffer crashes during first-run setup.
                "-ng",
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
            )


class MiniMaxTranscriber:
    """MiniMax ASR adapter with local chunking for long recordings.

    MiniMax's speech-to-text endpoint limits one request to 500 seconds and
    50 MB. Chunks are re-encoded as mono 16 kHz WAV before upload, then the
    returned timestamps are shifted back onto the original timeline.
    """

    def __init__(
        self,
        api_key_file: Path | None,
        ffmpeg: str,
        model: str = "asr-1.0",
        endpoint: str = "https://api.minimaxi.com/v1/speech_to_text",
        endpoint_profile: str = "minimax",
        language: str = "zh",
        chunk_seconds: int = 450,
        chunking: str = "silence",
        overlap_seconds: float = 2.0,
        silence_threshold_db: float = -35.0,
        silence_duration: float = 0.45,
        credential_store: CredentialStore | None = None,
        skip_silence: bool = True,
        silence_skip_threshold_db: float = -35.0,
        silence_skip_min_seconds: float = 5.0,
        cache_dir: Path | None = None,
    ):
        self.api_key_file = api_key_file
        self.credential_store = credential_store
        self.ffmpeg = ffmpeg
        self.model = model
        self.endpoint = endpoint
        self.endpoint_profile = endpoint_profile
        self.language = language
        self.chunk_seconds = chunk_seconds
        self.chunking = chunking
        self.overlap_seconds = overlap_seconds
        self.silence_threshold_db = silence_threshold_db
        self.silence_duration = silence_duration
        self.audio_options = dict(skip_silence=skip_silence,
                                  silence_skip_threshold_db=silence_skip_threshold_db,
                                  silence_skip_min_seconds=silence_skip_min_seconds)
        self.cache_dir = cache_dir
        self.audio_statistics: dict[str, Any] = {}
        self.cache_generation = ""
        try:
            validate_minimax_endpoint(endpoint, endpoint_profile)
        except ValueError as error:
            raise TranscriptionError(str(error)) from error

    @property
    def request_model(self) -> str:
        """Resolve only stt-hub compatibility aliases for wire requests."""
        if self.endpoint_profile == "stt-hub":
            return STT_HUB_MODEL_ALIASES.get(self.model, self.model)
        return self.model

    @property
    def provider_label(self) -> str:
        return "stt-hub" if self.endpoint_profile == "stt-hub" else "MiniMax"

    def _api_key(self) -> str:
        # Official MiniMax credentials are kept in PlugScribe's Keychain. The
        # file path remains a compatibility boundary for private stt-hub and
        # older installations; it is never copied into the Keychain.
        if self.credential_store is not None and self.endpoint_profile in {"minimax", "stt-hub"}:
            credential_name = "minimax" if self.endpoint_profile == "minimax" else "stt-hub"
            try:
                key = self.credential_store.get(credential_name)
            except (OSError, PermissionError, ValueError) as error:
                label = "MiniMax 凭据" if self.endpoint_profile == "minimax" else "stt-hub 凭据"
                raise TranscriptionError(f"无法读取 PlugScribe 的 {label}，请在设置中重新保存") from error
            if key:
                return key.strip()
            # Controlled compatibility for beta.1 configs: do not delete or
            # migrate the old file implicitly; use it until the user saves a
            # Keychain value through Settings.
            if self.api_key_file is None:
                label = "MiniMax API Key" if self.endpoint_profile == "minimax" else "stt-hub Token"
                raise TranscriptionError(f"尚未配置 {label}，请在设置中输入并保存")
        if self.api_key_file is None:
            raise TranscriptionError("未配置访问令牌，请在设置中完成配置")
        try:
            key = self.api_key_file.read_text(encoding="utf-8").strip()
        except OSError as error:
            raise TranscriptionError(f"MiniMax API Key 文件无法读取：{self.api_key_file}") from error
        if not key:
            raise TranscriptionError("MiniMax API Key 文件为空，请检查密钥文件")
        return key

    @staticmethod
    def _executable(value: str) -> str | None:
        candidate = Path(value).expanduser()
        if candidate.is_file() and candidate.stat().st_mode & 0o111:
            return str(candidate)
        return shutil.which(value)

    def _split_audio(self, audio_path: Path, temporary: Path) -> list[tuple[Path, float]]:
        executable = self._executable(self.ffmpeg)
        if not executable:
            raise TranscriptionError(f"找不到 FFmpeg：{self.ffmpeg}")
        try:
            chunks, self.audio_statistics = prepare_audio_chunks(
                audio_path, temporary, self.ffmpeg,
                target_seconds=self.chunk_seconds,
                overlap_seconds=self.overlap_seconds,
                chunking=self.chunking,
                silence_threshold_db=self.silence_threshold_db,
                silence_duration=self.silence_duration,
                **self.audio_options,
            )
            return chunks
        except (RuntimeError, OSError) as error:
            raise TranscriptionError(str(error)) from error

    def _chunk_cache_path(self, chunk: Path, offset: float) -> Path | None:
        if self.cache_dir is None:
            return None
        identity = json.dumps({"version": 1, "audio_hash": file_hash(chunk), "offset": offset,
                               "endpoint": self.endpoint, "profile": self.endpoint_profile,
                               "model": self.request_model, "language": self.language,
                               "generation": self.cache_generation}, sort_keys=True)
        return self.cache_dir / (hashlib.sha256(identity.encode()).hexdigest() + ".json")

    def _generation_path(self, task_id: str) -> Path | None:
        if self.cache_dir is None:
            return None
        return self.cache_dir / (hashlib.sha256(task_id.encode()).hexdigest() + ".generation.json")

    def _idempotency_key(self, chunk: Path) -> str:
        material = json.dumps({
            "endpoint": self.endpoint,
            "profile": self.endpoint_profile,
            "model": self.request_model,
            "language": self.language,
            "chunk_sha256": file_hash(chunk),
        }, sort_keys=True)
        return "plugscribe-" + hashlib.sha256(material.encode()).hexdigest()[:48]

    def start_new_attempt(self, task_id: str) -> None:
        """Explicit retranscription bypasses old chunks; later retries resume it."""
        path = self._generation_path(task_id)
        if path is not None:
            atomic_write_json(path, {"generation": uuid.uuid4().hex})

    @staticmethod
    def _multipart(fields: dict[str, str], file_path: Path) -> tuple[bytes, str]:
        boundary = f"----PlugScribe{uuid.uuid4().hex}"
        body: list[bytes] = []
        for name, value in fields.items():
            body.append(
                f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n{value}\r\n".encode()
            )
        content_type = "audio/wav" if file_path.suffix.lower() == ".wav" else "audio/mpeg"
        body.append(
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{file_path.name}\"\r\n"
            f"Content-Type: {content_type}\r\n\r\n".encode()
        )
        body.append(file_path.read_bytes())
        body.append(f"\r\n--{boundary}--\r\n".encode())
        return b"".join(body), boundary

    @staticmethod
    def _response_error(raw: bytes) -> str:
        try:
            payload = json.loads(raw.decode("utf-8"))
            base = payload.get("base_resp") if isinstance(payload, dict) else None
            if isinstance(base, dict) and base.get("status_msg"):
                return str(base["status_msg"])
            if isinstance(payload, dict):
                nested_error = payload.get("error")
                if isinstance(nested_error, dict):
                    for key in ("code", "type", "message", "detail"):
                        if nested_error.get(key):
                            if key in {"code", "type"} and nested_error.get("message"):
                                return f"{nested_error[key]}：{nested_error['message']}"
                            return str(nested_error[key])
                for key in ("code", "error_code", "message", "error", "msg"):
                    if payload.get(key):
                        return str(payload[key])
        except (UnicodeDecodeError, json.JSONDecodeError):
            pass
        return raw.decode("utf-8", errors="replace").strip()[-800:] or "接口未返回错误详情"

    def _wait_stt_hub_job(self, job_id: str, api_key: str) -> dict[str, Any]:
        """Wait for a job whose synchronous request exceeded the server wait limit."""
        parsed = urlsplit(self.endpoint)
        base_url = f"{parsed.scheme}://{parsed.netloc}"
        job_url = f"{base_url}/v1/transcriptions/{quote(job_id, safe='')}"
        headers = {"Authorization": f"Bearer {api_key}", "Accept": "application/json"}
        deadline = time.monotonic() + STT_HUB_JOB_TIMEOUT_SECONDS
        delay = STT_HUB_JOB_POLL_INITIAL_SECONDS
        while time.monotonic() < deadline:
            try:
                request = Request(job_url, headers=headers)
                with urlopen(request, timeout=30) as response:
                    job = json.loads(response.read().decode("utf-8"))
            except HTTPError as error:
                error.close()
                if error.code in {401, 403, 404}:
                    raise TranscriptionError(
                        f"{self.provider_label} 任务状态读取失败（HTTP {error.code}）"
                    ) from error
                time.sleep(delay)
                delay = min(delay * 1.5, STT_HUB_JOB_POLL_MAX_SECONDS)
                continue
            except (URLError, OSError, UnicodeDecodeError, json.JSONDecodeError):
                time.sleep(delay)
                delay = min(delay * 1.5, STT_HUB_JOB_POLL_MAX_SECONDS)
                continue
            if not isinstance(job, dict):
                raise TranscriptionError(f"{self.provider_label} 任务状态不是对象")
            status = str(job.get("status") or "")
            if status == "completed":
                try:
                    request = Request(job_url + "/result", headers=headers)
                    with urlopen(request, timeout=30) as response:
                        result = json.loads(response.read().decode("utf-8"))
                except (HTTPError, URLError, OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
                    raise TranscriptionError(
                        f"{self.provider_label} 任务结果读取失败"
                    ) from error
                if not isinstance(result, dict):
                    raise TranscriptionError(f"{self.provider_label} 任务结果不是对象")
                return result
            if status in {"failed", "cancelled"}:
                detail = job.get("error") or status
                raise TranscriptionError(f"{self.provider_label} 转录任务{status}：{detail}")
            time.sleep(delay)
            delay = min(delay * 1.5, STT_HUB_JOB_POLL_MAX_SECONDS)
        raise TranscriptionError(f"{self.provider_label} 转录任务等待超时")

    def _request_chunk(self, chunk: Path, api_key: str) -> dict[str, Any]:
        fields = {
            "model": self.request_model,
            "response_format": "verbose_json",
            "timestamp_level": "sentence",
            "stream": "false",
        }
        if self.language:
            fields["language"] = self.language
        body, boundary = self._multipart(fields, chunk)
        idempotency_key = self._idempotency_key(chunk) if self.endpoint_profile == "stt-hub" else None
        deadline = (
            time.monotonic() + STT_HUB_JOB_TIMEOUT_SECONDS
            if self.endpoint_profile == "stt-hub"
            else None
        )
        delay = STT_HUB_JOB_POLL_INITIAL_SECONDS
        while True:
            headers = {
                "Authorization": f"Bearer {api_key}",
                "Content-Type": f"multipart/form-data; boundary={boundary}",
                "Accept": "application/json",
                "language": self.language,
            }
            if idempotency_key:
                headers["Idempotency-Key"] = idempotency_key
            request = Request(self.endpoint, data=body, method="POST", headers=headers)
            try:
                with urlopen(request, timeout=300) as response:
                    raw = response.read()
                break
            except HTTPError as error:
                raw = error.read()
                error.close()
                if self.endpoint_profile == "stt-hub" and error.code == 504:
                    job_id = error.headers.get("X-STT-Job-ID") if error.headers else None
                    if job_id:
                        return self._wait_stt_hub_job(job_id, api_key)
                    if deadline is not None and time.monotonic() < deadline:
                        # The server keeps the accepted job after its 30-second
                        # synchronous wait. Re-send the same idempotent request
                        # so the next wait observes the existing job.
                        time.sleep(delay)
                        delay = min(delay * 1.5, STT_HUB_JOB_POLL_MAX_SECONDS)
                        continue
                if self.endpoint_profile == "minimax" and error.code == 422:
                    try:
                        failure = json.loads(raw)
                        detail = failure.get("error", {})
                        message = str(detail.get("message", ""))
                        if (detail.get("type") == "unprocessable_entity_error"
                                and "No clear speaker was detected" in message
                                and "(711)" in message):
                            # A noise-only window is a completed empty chunk, not
                            # a failure of the remaining recording. Cache it normally.
                            return {"text": "", "segments": [], "no_speech": True}
                    except (ValueError, TypeError, AttributeError):
                        pass
                raise TranscriptionError(f"{self.provider_label} 语音识别失败（HTTP {error.code}）：{self._response_error(raw)}") from error
            except URLError as error:
                raise TranscriptionError(f"{self.provider_label} 网络请求失败：{error.reason}") from error
            except OSError as error:
                raise TranscriptionError(f"{self.provider_label} 网络请求失败：{error}") from error
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise TranscriptionError(f"{self.provider_label} 返回的结果不是有效 JSON") from error
        if not isinstance(payload, dict):
            raise TranscriptionError(f"{self.provider_label} 返回的结果不是对象")
        base = payload.get("base_resp")
        if isinstance(base, dict) and int(base.get("status_code", 0) or 0) != 0:
            raise TranscriptionError(f"{self.provider_label} 语音识别失败：{self._response_error(raw)}")
        if self.endpoint_profile == "stt-hub" and payload.get("error"):
            raise TranscriptionError(f"{self.provider_label} 语音识别失败：{self._response_error(raw)}")
        return payload

    def transcribe(self, audio_path: Path, *, task_id: str, content_hash: str, source_filename: str) -> dict[str, Any]:
        all_segments: list[Segment] = []
        api_key: str | None = None
        cached_chunks = 0
        requested_chunks = 0
        self.audio_statistics = {}
        self.cache_generation = ""
        generation_path = self._generation_path(task_id)
        if generation_path is not None and generation_path.is_file():
            try:
                self.cache_generation = str(json.loads(generation_path.read_text())["generation"])
            except (OSError, ValueError, KeyError, TypeError) as error:
                raise TranscriptionError("转录缓存进度无法读取，请检查本地缓存") from error
        with tempfile.TemporaryDirectory(prefix="plugscribe-minimax-") as temporary_dir:
            chunks = self._split_audio(audio_path, Path(temporary_dir))
            for chunk_index, (chunk, offset) in enumerate(chunks):
                cache_path = self._chunk_cache_path(chunk, offset)
                payload = None
                if cache_path and cache_path.is_file():
                    try:
                        cached = json.loads(cache_path.read_text(encoding="utf-8"))
                        if cached.get("payload_hash") == hashlib.sha256(
                            json.dumps(cached["payload"], sort_keys=True).encode()).hexdigest():
                            payload = cached["payload"]
                    except (OSError, ValueError, KeyError, TypeError, AttributeError):
                        pass
                if payload is None:
                    api_key = api_key or self._api_key()
                    payload = self._request_chunk(chunk, api_key)
                    requested_chunks += 1
                else:
                    cached_chunks += 1
                transcript = transcript_from_engine_json(
                    payload,
                    language=self.language,
                    engine=self.provider_label,
                    model=self.request_model,
                )
                if cache_path is not None:
                    atomic_write_json(cache_path, {
                        "payload": payload,
                        "payload_hash": hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest(),
                    })
                chunk_segments: list[Segment] = []
                if transcript.segments:
                    for segment in transcript.segments:
                        chunk_segments.append(Segment(
                            start=segment.start + offset,
                            end=segment.end + offset,
                            text=segment.text,
                            speaker=segment.speaker,
                            provider_speaker=segment.speaker,
                            speaker_chunk=chunk_index,
                        ))
                elif transcript.text:
                    duration = float(payload.get("duration") or self.chunk_seconds)
                    chunk_segments.append(Segment(offset, offset + duration, transcript.text))
                chunk_segments = _align_chunk_speakers(
                    chunk_segments,
                    all_segments,
                )
                all_segments = _merge_overlap_duplicates(
                    all_segments + chunk_segments,
                    max_overlap_seconds=self.overlap_seconds + 0.1,
                )

        speakers = {segment.speaker for segment in all_segments if segment.speaker}
        text = "\n".join(segment.text for segment in all_segments).strip()
        result = Transcript(
            text=text,
            segments=tuple(all_segments),
            language=self.language,
            engine=self.provider_label,
            model=self.request_model,
        ).to_dict(task_id=task_id, content_hash=content_hash, source_filename=source_filename)
        result["processing"].update({
            "provider": self.endpoint_profile,
            "chunks": len(chunks),
            "n_speakers": len(speakers) if speakers and not any(
                segment.provider_speaker and segment.speaker is None for segment in all_segments) else None,
            "n_speaker_labels": len(speakers),
            "speaker_count_source": "merged_labels",
            "speaker_identity_verified": False,
            "diarization_warnings": (["provider_labels_are_anonymous_and_unverified"] if speakers else []) + (
                ["unresolved_chunk_speaker_mapping"] if any(
                    segment.provider_speaker and segment.speaker is None for segment in all_segments) else []),
            "chunking": self.chunking,
            "overlap_seconds": self.overlap_seconds,
            "cached_chunks": cached_chunks,
            "requested_chunks": requested_chunks,
            **self.audio_statistics,
        })
        if self.request_model != self.model:
            result["processing"]["requested_model"] = self.model
        return result


def build_transcriber(config: Config, credential_store: CredentialStore | None = None) -> TranscriptionProvider:
    audio_options = dict(skip_silence=config.skip_silence,
                         silence_skip_threshold_db=config.silence_skip_threshold_db,
                         silence_skip_min_seconds=config.silence_skip_min_seconds)
    if config.transcription_provider == "minimax":
        if config.minimax_endpoint_profile == "stt-hub":
            chunk_seconds = config.stt_hub_chunk_seconds
            chunking = config.stt_hub_chunking
            overlap_seconds = config.stt_hub_overlap_seconds
            silence_threshold_db = config.stt_hub_silence_threshold_db
            silence_duration = config.stt_hub_silence_duration
        else:
            chunk_seconds = config.minimax_chunk_seconds
            chunking = config.minimax_chunking
            overlap_seconds = config.minimax_overlap_seconds
            silence_threshold_db = config.minimax_silence_threshold_db
            silence_duration = config.minimax_silence_duration
        return MiniMaxTranscriber(
            config.stt_hub_api_key_file if config.minimax_endpoint_profile == "stt-hub" else config.minimax_api_key_file,
            config.ffmpeg,
            credential_store=credential_store,
            model=config.minimax_model,
            endpoint=config.minimax_endpoint,
            endpoint_profile=config.minimax_endpoint_profile,
            language=config.language,
            chunk_seconds=chunk_seconds,
            chunking=chunking,
            overlap_seconds=overlap_seconds,
            silence_threshold_db=silence_threshold_db,
            silence_duration=silence_duration,
            cache_dir=Path(config.app_data_dir) / "transcription-chunks",
            **audio_options,
        )
    return WhisperCppTranscriber(config.whisper_cli, config.ffmpeg, config.model_path, config.language,
                                 config.threads, **audio_options)

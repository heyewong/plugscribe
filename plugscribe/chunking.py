from __future__ import annotations

import re
import array
import math
import shutil
import subprocess
import sys
import tempfile
import wave
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class SilenceGap:
    start: float
    end: float


@dataclass(frozen=True)
class AudioChunk:
    start: float
    end: float


class SilenceDetectionUnavailable(RuntimeError):
    """The selected FFmpeg build does not provide the optional filter."""


_SILENCE_START = re.compile(r"silence_start:\s*(?P<value>[0-9.]+)")
_SILENCE_END = re.compile(r"silence_end:\s*(?P<value>[0-9.]+)")


def parse_silencedetect(output: str, duration: float | None = None) -> list[SilenceGap]:
    gaps: list[SilenceGap] = []
    start: float | None = None
    for line in output.splitlines():
        start_match = _SILENCE_START.search(line)
        if start_match:
            start = float(start_match.group("value"))
            continue
        end_match = _SILENCE_END.search(line)
        if end_match and start is not None:
            end = float(end_match.group("value"))
            if end > start:
                gaps.append(SilenceGap(start, end))
            start = None
    if start is not None and duration is not None and duration > start:
        gaps.append(SilenceGap(start, duration))
    return gaps


def plan_chunks(
    duration: float,
    silences: list[SilenceGap],
    *,
    target_seconds: int,
    overlap_seconds: float = 2.0,
    minimum_seconds: float = 30.0,
    boundary_search_seconds: float = 15.0,
) -> list[AudioChunk]:
    """Plan API windows around silence without exceeding the API limit.

    A cut is placed at the beginning of a long-enough silence close to the
    target. The next window starts a little before that cut, preserving words
    which straddle the boundary. The transcriber later removes exact duplicate
    segments returned from the overlap.
    """
    duration = max(0.0, float(duration))
    maximum = 480.0
    target = min(maximum, max(minimum_seconds, float(target_seconds)))
    overlap = max(0.0, min(float(overlap_seconds), 10.0))
    if duration <= 0:
        return []
    result: list[AudioChunk] = []
    cursor = 0.0
    while cursor < duration - 0.01:
        if cursor + target >= duration - 0.01:
            end = duration
        else:
            target_end = min(duration, cursor + target)
            candidates = [
                gap for gap in silences
                if gap.start >= cursor + minimum_seconds
                and gap.start <= min(duration, cursor + maximum, target_end + boundary_search_seconds)
                and gap.end > gap.start
            ]
            if candidates:
                chosen = min(candidates, key=lambda gap: abs(gap.start - target_end))
                end = chosen.start
            else:
                end = min(duration, cursor + target, cursor + maximum)
        if end <= cursor + 0.5:
            end = min(duration, cursor + maximum)
        result.append(AudioChunk(round(cursor, 3), round(end, 3)))
        if end >= duration - 0.01:
            break
        cursor = max(cursor + 0.5, end - overlap)
    return result


def probe_duration(audio_path: Path, ffmpeg: str) -> float:
    executable = shutil.which(ffmpeg) if not Path(ffmpeg).is_file() else ffmpeg
    if not executable:
        raise RuntimeError(f"找不到 FFmpeg：{ffmpeg}")
    sibling = Path(executable).resolve().with_name("ffprobe.exe" if sys.platform == "win32" else "ffprobe")
    ffprobe = str(sibling) if sibling.is_file() else shutil.which("ffprobe")
    if not ffprobe:
        raise RuntimeError("找不到 ffprobe，无法进行静音感知切片")
    result = subprocess.run(
        [ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(audio_path)],
        capture_output=True, text=True, check=False,
    )
    try:
        duration = float(result.stdout.strip())
    except ValueError as error:
        raise RuntimeError(f"无法读取音频时长：{audio_path}") from error
    if duration <= 0:
        raise RuntimeError(f"音频时长无效：{audio_path}")
    return duration


def detect_silences(
    audio_path: Path,
    ffmpeg: str,
    *,
    threshold_db: float = -35.0,
    minimum_duration: float = 0.45,
) -> list[SilenceGap]:
    executable = shutil.which(ffmpeg) if not Path(ffmpeg).is_file() else ffmpeg
    if not executable:
        raise RuntimeError(f"找不到 FFmpeg：{ffmpeg}")
    result = subprocess.run(
        [
            executable, "-v", "info", "-nostdin", "-i", str(audio_path),
            "-af", f"silencedetect=noise={threshold_db}dB:d={minimum_duration}",
            "-f", "null", "-",
        ],
        capture_output=True, text=True, check=False,
    )
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()[-1200:]
        lowered = detail.lower()
        filter_list = subprocess.run(
            [executable, "-hide_banner", "-filters"],
            capture_output=True,
            text=True,
            check=False,
        )
        has_silencedetect = "silencedetect" in (
            (filter_list.stdout or "") + (filter_list.stderr or "")
        ).lower()
        filter_error = any(
            marker in lowered
            for marker in ("no such filter", "unknown filter", "filter not found", "not found")
        )
        if ("silencedetect" in lowered and filter_error) or not has_silencedetect:
            raise SilenceDetectionUnavailable(
                f"静音检测不可用（当前 FFmpeg 不包含 silencedetect）：{detail}"
            )
        raise RuntimeError(f"静音检测失败：{detail or 'FFmpeg 返回失败'}")
    return parse_silencedetect(result.stderr or result.stdout, probe_duration(audio_path, ffmpeg))


def detect_pcm_silences(
    audio_path: Path, ffmpeg: str, *, threshold_db: float, minimum_duration: float,
) -> list[SilenceGap]:
    """Bounded-memory fallback for bundled FFmpeg builds without silencedetect.

    Decode on disk, scan 100 ms frames using peak amplitude (conservative for
    quiet speech), and include a silence which continues to end of file.
    """
    with tempfile.TemporaryDirectory(prefix="plugscribe-silence-") as directory:
        pcm = Path(directory) / "audio.wav"
        result = subprocess.run([
            ffmpeg, "-v", "error", "-nostdin", "-y", "-i", str(audio_path),
            "-map", "0:a:0", "-ac", "1", "-ar", "16000",
            "-f", "wav", "-c:a", "pcm_s16le", str(pcm),
        ], capture_output=True, text=True, check=False)
        if result.returncode != 0 or not pcm.is_file():
            raise RuntimeError(f"静音检测解码失败：{(result.stderr or result.stdout).strip()[-1200:]}")
        threshold = 32768 * math.pow(10, threshold_db / 20)
        gaps: list[SilenceGap] = []
        start: float | None = None
        count = 0
        with wave.open(str(pcm), "rb") as handle:
            while data := handle.readframes(1600):
                samples = array.array("h")
                samples.frombytes(data)
                if sys.byteorder != "little":
                    samples.byteswap()
                position = count / 16000
                quiet = max((abs(sample) for sample in samples), default=0) <= threshold
                if quiet and start is None:
                    start = position
                elif not quiet and start is not None:
                    if position - start >= minimum_duration:
                        gaps.append(SilenceGap(start, position))
                    start = None
                count += len(samples)
        if start is not None and count / 16000 - start >= minimum_duration:
            gaps.append(SilenceGap(start, count / 16000))
        return gaps


def plan_speech_chunks(
    duration: float, silences: list[SilenceGap], *, target_seconds: int,
    overlap_seconds: float, skip_silence: bool = True,
    minimum_silence: float = 5.0, padding: float = 0.3, silence_boundaries: bool = True,
) -> list[AudioChunk]:
    """Keep original-time speech windows; overlaps never cross removed gaps."""
    if not skip_silence:
        return plan_chunks(duration, silences if silence_boundaries else [],
                           target_seconds=target_seconds, overlap_seconds=overlap_seconds)
    removed: list[SilenceGap] = []
    for gap in sorted(silences, key=lambda item: item.start):
        start, end = max(0.0, gap.start), min(duration, gap.end)
        if end - start < minimum_silence:
            continue
        # Keep a little context on both sides, but send nothing for an
        # entirely silent recording.
        start = start + padding if start > 0 else 0.0
        end = end - padding if end < duration else duration
        if end <= start:
            continue
        if removed and start <= removed[-1].end:
            removed[-1] = SilenceGap(removed[-1].start, max(end, removed[-1].end))
        else:
            removed.append(SilenceGap(start, end))
    chunks: list[AudioChunk] = []
    cursor = 0.0
    for gap in [*removed, SilenceGap(duration, duration)]:
        if gap.start > cursor:
            boundaries = [SilenceGap(item.start - cursor, item.end - cursor)
                          for item in silences if cursor <= item.start < gap.start]
            windows = plan_chunks(gap.start - cursor, boundaries if silence_boundaries else [],
                                  target_seconds=target_seconds, overlap_seconds=overlap_seconds)
            chunks.extend(AudioChunk(round(item.start + cursor, 3), round(item.end + cursor, 3))
                          for item in windows)
        cursor = max(cursor, gap.end)
    return chunks


def prepare_audio_chunks(
    audio_path: Path, temporary: Path, ffmpeg: str, *, target_seconds: int = 240,
    overlap_seconds: float = 2.0, chunking: str = "silence", skip_silence: bool = True,
    silence_skip_threshold_db: float = -35.0, silence_skip_min_seconds: float = 5.0,
    silence_threshold_db: float = -35.0, silence_duration: float = 0.45,
) -> tuple[list[tuple[Path, float]], dict[str, float | bool]]:
    """Provider-independent preprocessing, including fixed-boundary mode."""
    duration = probe_duration(audio_path, ffmpeg)
    gaps: list[SilenceGap] = []
    if skip_silence or chunking == "silence":
        threshold = silence_skip_threshold_db if skip_silence else silence_threshold_db
        try:
            gaps = detect_silences(audio_path, ffmpeg, threshold_db=threshold,
                                   minimum_duration=silence_duration)
        except SilenceDetectionUnavailable:
            gaps = detect_pcm_silences(audio_path, ffmpeg, threshold_db=threshold,
                                       minimum_duration=silence_duration)
    plans = plan_speech_chunks(duration, gaps, target_seconds=target_seconds,
                              overlap_seconds=overlap_seconds, skip_silence=skip_silence,
                              minimum_silence=silence_skip_min_seconds,
                              silence_boundaries=chunking == "silence")
    paths = extract_chunks(audio_path, temporary, plans, ffmpeg)
    # Count the union, rather than charging overlaps against silence savings.
    retained = 0.0
    previous_end = 0.0
    for chunk in plans:
        retained += max(0.0, chunk.end - max(previous_end, chunk.start))
        previous_end = max(previous_end, chunk.end)
    return list(zip(paths, (chunk.start for chunk in plans))), {
        "audio_seconds": duration,
        "planned_audio_seconds": round(sum(chunk.end - chunk.start for chunk in plans), 3),
        "skipped_silence_seconds": round(max(0.0, duration - retained), 3),
        "skip_silence": skip_silence,
    }


def extract_chunks(
    audio_path: Path,
    temporary: Path,
    chunks: list[AudioChunk],
    ffmpeg: str,
) -> list[Path]:
    executable = shutil.which(ffmpeg) if not Path(ffmpeg).is_file() else ffmpeg
    if not executable:
        raise RuntimeError(f"找不到 FFmpeg：{ffmpeg}")
    paths: list[Path] = []
    for index, chunk in enumerate(chunks):
        # PCM WAV keeps the bundled LGPL-only FFmpeg path usable; remote
        # providers accept WAV and whisper.cpp consumes it directly.
        output = temporary / f"chunk-{index:04d}.wav"
        result = subprocess.run(
            [
                executable, "-v", "error", "-nostdin", "-y",
                "-ss", str(chunk.start), "-i", str(audio_path),
                "-t", str(max(0.1, chunk.end - chunk.start)),
                "-map", "0:a:0", "-ac", "1", "-ar", "16000",
                "-c:a", "pcm_s16le", str(output),
            ],
            capture_output=True, text=True, check=False,
        )
        if result.returncode != 0 or not output.is_file():
            detail = (result.stderr or result.stdout).strip()[-1200:]
            raise RuntimeError(f"音频切片失败：{detail or output.name}")
        paths.append(output)
    return paths

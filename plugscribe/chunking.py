from __future__ import annotations

import re
import shutil
import subprocess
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


def parse_silencedetect(output: str) -> list[SilenceGap]:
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
    target = max(minimum_seconds, float(target_seconds))
    maximum = 480.0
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
    ffprobe = shutil.which("ffprobe")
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
    return parse_silencedetect(result.stderr or result.stdout)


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

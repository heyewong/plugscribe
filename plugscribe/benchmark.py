from __future__ import annotations

import json
import re
import statistics
from pathlib import Path
from typing import Any


_SRT_TIME = re.compile(
    r"(?P<start>\d{2}:\d{2}:\d{2}[,.]\d{3})\s+-->\s+(?P<end>\d{2}:\d{2}:\d{2}[,.]\d{3})"
)
_SPEAKER = re.compile(r"^(?P<speaker>[^:：]{1,30})[:：]\s*(?P<text>.*)$")
_PUNCTUATION = set("，。！？；：、,.!?;:‘’“”\"'（）()【】[]《》<>—-…·/\\")


def _time(value: str) -> float:
    value = value.replace(",", ".")
    hours, minutes, seconds = value.split(":")
    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)


def parse_srt(path: Path) -> list[dict[str, Any]]:
    blocks = re.split(r"\n\s*\n", path.read_text(encoding="utf-8").replace("\r\n", "\n").strip())
    segments: list[dict[str, Any]] = []
    for block in blocks:
        lines = [line.strip() for line in block.splitlines() if line.strip()]
        if len(lines) < 3:
            continue
        match = _SRT_TIME.search(lines[1])
        if not match:
            continue
        text = " ".join(lines[2:]).strip()
        speaker_match = _SPEAKER.match(text)
        speaker = speaker_match.group("speaker").strip() if speaker_match else None
        if speaker_match:
            text = speaker_match.group("text").strip()
        segments.append({
            "start": _time(match.group("start")),
            "end": _time(match.group("end")),
            "text": text,
            "speaker": speaker,
        })
    return segments


def parse_reference_txt(path: Path) -> list[dict[str, Any]]:
    """Parse the line-oriented export as a secondary sanity check."""
    lines = path.read_text(encoding="utf-8").replace("\r\n", "\n").splitlines()
    started = False
    current: dict[str, Any] | None = None
    segments: list[dict[str, Any]] = []
    for line in lines:
        if line.strip() == "文字记录:":
            started = True
            continue
        if not started:
            continue
        match = re.match(r"^(?P<speaker>[^\s]+)\s+(?P<time>\d{2}:\d{2})\s*$", line.strip())
        if match:
            if current:
                segments.append(current)
            minutes, seconds = match.group("time").split(":")
            current = {
                "start": int(minutes) * 60 + int(seconds),
                "end": None,
                "speaker": match.group("speaker"),
                "text": "",
            }
        elif current and line.strip():
            current["text"] = f"{current['text']} {line.strip()}".strip()
    if current:
        segments.append(current)
    return segments


def _normalise(value: str, *, punctuation: bool) -> str:
    result = re.sub(r"\s+", "", value).lower()
    if not punctuation:
        result = "".join(char for char in result if char not in _PUNCTUATION)
    return result


def _edit_distance(left: str, right: str) -> int:
    if len(left) < len(right):
        left, right = right, left
    previous = list(range(len(right) + 1))
    for left_index, left_char in enumerate(left, 1):
        current = [left_index]
        for right_index, right_char in enumerate(right, 1):
            current.append(min(
                current[-1] + 1,
                previous[right_index] + 1,
                previous[right_index - 1] + (left_char != right_char),
            ))
        previous = current
    return previous[-1]


def _text_metrics(reference: str, hypothesis: str) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for label, keep_punctuation in (("with_punctuation", True), ("content_only", False)):
        expected = _normalise(reference, punctuation=keep_punctuation)
        actual = _normalise(hypothesis, punctuation=keep_punctuation)
        distance = _edit_distance(expected, actual)
        result[label] = {
            "reference_chars": len(expected),
            "hypothesis_chars": len(actual),
            "edit_distance": distance,
            "cer": round(distance / max(1, len(expected)), 4),
        }
    result["punctuation_or_format_delta"] = max(
        0,
        result["with_punctuation"]["edit_distance"] - result["content_only"]["edit_distance"],
    )
    return result


def _boundary_metrics(reference: list[dict[str, Any]], hypothesis: list[dict[str, Any]]) -> dict[str, Any]:
    ref_ends = [float(segment["end"]) for segment in reference]
    hyp_ends = [float(segment.get("end", segment.get("start", 0))) for segment in hypothesis]
    errors = [min((abs(value - target) for target in ref_ends), default=0.0) for value in hyp_ends]
    durations = [float(segment.get("end", 0)) - float(segment.get("start", 0)) for segment in hypothesis]
    return {
        "reference_segments": len(reference),
        "hypothesis_segments": len(hypothesis),
        "segment_count_delta": len(hypothesis) - len(reference),
        "hypothesis_end_boundary_mae_seconds": round(statistics.mean(errors), 3) if errors else None,
        "hypothesis_end_boundary_median_seconds": round(statistics.median(errors), 3) if errors else None,
        "hypothesis_end_within_1s": round(sum(error <= 1 for error in errors) / max(1, len(errors)), 4),
        "hypothesis_end_within_2s": round(sum(error <= 2 for error in errors) / max(1, len(errors)), 4),
        "hypothesis_segment_duration_median_seconds": round(statistics.median(durations), 3) if durations else None,
        "hypothesis_segment_duration_max_seconds": round(max(durations), 3) if durations else None,
    }


def _speaker_metrics(reference: list[dict[str, Any]], hypothesis: list[dict[str, Any]]) -> dict[str, Any]:
    reference_speakers = sorted({str(item["speaker"]) for item in reference if item.get("speaker")})
    hypothesis_speakers = sorted({str(item["speaker"]) for item in hypothesis if item.get("speaker")})
    return {
        "reference_speakers": reference_speakers,
        "reference_speaker_count": len(reference_speakers),
        "hypothesis_speakers": hypothesis_speakers,
        "hypothesis_speaker_count": len(hypothesis_speakers),
        "speaker_information_present": bool(hypothesis_speakers),
    }


def run_benchmark(
    audio_path: Path,
    hypothesis_path: Path,
    reference_txt_path: Path,
    reference_srt_path: Path,
) -> dict[str, Any]:
    hypothesis = json.loads(hypothesis_path.read_text(encoding="utf-8"))
    if not isinstance(hypothesis, dict):
        raise ValueError("hypothesis 必须是 transcript.json 对象")
    reference_srt = parse_srt(reference_srt_path)
    reference_txt = parse_reference_txt(reference_txt_path)
    hypothesis_segments = hypothesis.get("segments") or []
    reference_srt_text = "\n".join(str(item["text"]) for item in reference_srt)
    reference_txt_text = "\n".join(str(item["text"]) for item in reference_txt)
    hypothesis_text = str(hypothesis.get("text") or "")
    srt_text_metrics = _text_metrics(reference_srt_text, hypothesis_text)
    txt_text_metrics = _text_metrics(reference_txt_text, hypothesis_text)
    return {
        "audio": str(audio_path),
        "hypothesis": str(hypothesis_path),
        "reference_txt": str(reference_txt_path),
        "reference_srt": str(reference_srt_path),
        "processing": hypothesis.get("processing") or {},
        "reference": {
            "srt_segments": len(reference_srt),
            "txt_speaker_lines": len(reference_txt),
            "srt_text_chars": len(_normalise(reference_srt_text, punctuation=True)),
            "txt_text_chars": len(_normalise(reference_txt_text, punctuation=True)),
        },
        "hypothesis": {
            "segments": len(hypothesis_segments),
            "text_chars": len(_normalise(hypothesis_text, punctuation=True)),
        },
        # Keep SRT as the backwards-compatible primary text metric, while
        # exposing TXT metrics separately because TXT and SRT can differ in
        # line breaks, punctuation and editorial cleanup.
        "text": srt_text_metrics,
        "text_by_reference": {
            "srt": srt_text_metrics,
            "txt": txt_text_metrics,
            "srt_vs_txt": _text_metrics(reference_srt_text, reference_txt_text),
        },
        "segmentation": _boundary_metrics(reference_srt, hypothesis_segments),
        "speakers": _speaker_metrics(reference_srt, hypothesis_segments),
        "interpretation": {
            "model_accuracy": "用 content_only.cer 判断；它忽略标点和空白，主要反映识别文字差异。",
            "segmentation_quality": "用片段数量、边界距离和片段时长判断；不把分段差异计入文字 CER。",
            "punctuation_quality": "with_punctuation 与 content_only 的 edit_distance 差值反映标点/格式额外误差。",
            "speaker_quality": "当前只检查是否保留说话人信息和人数；说话人名称不要求与参考名称同 ID。",
        },
    }


def markdown_report(report: dict[str, Any]) -> str:
    processing = report.get("processing") or {}
    text = report["text"]
    text_by_reference = report.get("text_by_reference") or {"srt": text}
    txt_text = text_by_reference.get("txt", text)
    segmentation = report["segmentation"]
    speakers = report["speakers"]
    lines = [
        "# PlugScribe 转录基准测试",
        "",
        f"- 音频：`{Path(report['audio']).name}`",
        f"- 引擎：`{processing.get('engine', 'unknown')}` / `{processing.get('provider', 'n/a')}`",
        f"- 参考 SRT：{report['reference']['srt_segments']} 段；候选：{report['hypothesis']['segments']} 段",
        "",
        "## 结论摘要",
        "",
        f"- 文字准确度（SRT 去标点 CER）：`{text['content_only']['cer']}`；TXT 去标点 CER：`{txt_text['content_only']['cer']}`。",
        f"- SRT 带标点 CER：`{text['with_punctuation']['cer']}`；TXT 带标点 CER：`{txt_text['with_punctuation']['cer']}`。",
        f"- 分段边界：候选片段末端到最近参考边界平均 `{segmentation['hypothesis_end_boundary_mae_seconds']} 秒`，2 秒内比例 `{segmentation['hypothesis_end_within_2s']}`。",
        f"- 说话人：参考 `{speakers['reference_speaker_count']}` 位；候选保留 `{speakers['hypothesis_speaker_count']}` 位。",
        "",
        "## 如何区分问题",
        "",
        "- 去标点 CER 高（TXT 和 SRT 都高）：优先归因于模型识别、语言/音频质量或词汇问题。",
        "- 去标点 CER 尚可但边界误差大：优先归因于切片、VAD、重叠和断句策略。",
        "- 带标点 CER 明显高于去标点 CER：优先归因于标点恢复或输出格式，而非音频切片。",
        "- 参考有说话人而候选没有：属于 provider/diarization 能力或适配层问题，不是 VAD 本身。",
        "",
        "## 指标",
        "",
        f"- 字符编辑距离（去标点 / 带标点）：`{text['content_only']['edit_distance']}` / `{text['with_punctuation']['edit_distance']}`",
        f"- TXT 字符编辑距离（去标点 / 带标点）：`{txt_text['content_only']['edit_distance']}` / `{txt_text['with_punctuation']['edit_distance']}`",
        f"- 片段数差：`{segmentation['segment_count_delta']}`；候选最长片段：`{segmentation['hypothesis_segment_duration_max_seconds']} 秒`",
        f"- 候选边界 1 秒 / 2 秒内比例：`{segmentation['hypothesis_end_within_1s']}` / `{segmentation['hypothesis_end_within_2s']}`",
        "",
        "原始 JSON 报告与输入文件路径见同目录。",
        "",
    ]
    return "\n".join(lines)

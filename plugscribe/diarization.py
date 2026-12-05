"""Local, recording-wide speaker diarization, independent of ASR chunks."""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
from collections import Counter, defaultdict
from pathlib import Path
from urllib.request import urlopen


MODEL_ROOT_URL = "https://github.com/k2-fsa/sherpa-onnx/releases/download"
SEGMENTATION_URL = MODEL_ROOT_URL + "/speaker-segmentation-models/sherpa-onnx-pyannote-segmentation-3-0.tar.bz2"
SEGMENTATION_ARCHIVE_SHA256 = "24615ee884c897d9d2ba09bb4d30da6bb1b15e685065962db5b02e76e4996488"
SEGMENTATION_SHA256 = "d582f4b4c6b48205de7e0643c57df0df5615a3c176189be3fc461e9d18827b5d"
EMBEDDING_URL = MODEL_ROOT_URL + "/speaker-recongition-models/wespeaker_zh_cnceleb_resnet34_LM.onnx"
EMBEDDING_SHA256 = "87d1d5068397f3792c730570b53d66cd8be1da7ea22dd04f5b6706d96a3cd168"
MODEL_ID = "pyannote-segmentation-3.0-int8+wespeaker-cnceleb-resnet34-lm"
MODEL_BYTES = 32 * 1024 * 1024
TURN_PATTERN = re.compile(r"^(\d+\.\d+) -- (\d+\.\d+) speaker_(\d+)(?: confidence=(-?[\d.]+|n/a))?$")


def runtime_executable(ffmpeg: str) -> Path | None:
    resolved = shutil.which(ffmpeg) or ffmpeg
    candidate = Path(resolved).resolve().parent / "diarization/bin/sherpa-onnx-offline-speaker-diarization"
    return candidate if candidate.is_file() and os.access(candidate, os.X_OK) else None


def model_directory(app_data: Path) -> Path:
    return app_data / "models" / "diarization"


def status(app_data: Path, ffmpeg: str) -> dict:
    directory = model_directory(app_data)
    return {"runtime_ready": runtime_executable(ffmpeg) is not None,
            "models_ready": all((directory / name).is_file() for name in ("segmentation.onnx", "embedding.onnx")),
            "required_bytes": MODEL_BYTES}


def _sha256(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def install_models(app_data: Path, *, opener=urlopen) -> None:
    directory = model_directory(app_data)
    directory.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(directory).free < MODEL_BYTES * 3:
        raise OSError("说话人模型安装需要约 96 MiB 可用空间")
    # Validate both files before replacing either installed model.
    with tempfile.TemporaryDirectory(prefix=".diarization-", dir=directory) as temporary:
        root = Path(temporary)
        for url, name, digest in ((SEGMENTATION_URL, "segmentation.tar.bz2", SEGMENTATION_ARCHIVE_SHA256),
                                  (EMBEDDING_URL, "embedding.onnx", EMBEDDING_SHA256)):
            with opener(url, timeout=60) as response, (root / name).open("wb") as output:
                shutil.copyfileobj(response, output)
            if _sha256(root / name) != digest:
                raise ValueError("说话人模型下载校验失败，请重试")
        with tarfile.open(root / "segmentation.tar.bz2") as archive:
            # Extract one regular member; never unpack arbitrary archive paths.
            member = archive.getmember("sherpa-onnx-pyannote-segmentation-3-0/model.int8.onnx")
            if not member.isfile():
                raise ValueError("说话人分段模型归档无效")
            with archive.extractfile(member) as source, (root / "segmentation.onnx").open("wb") as output:
                shutil.copyfileobj(source, output)
        if _sha256(root / "segmentation.onnx") != SEGMENTATION_SHA256:
            raise ValueError("说话人分段模型校验失败")
        for name in ("segmentation.onnx", "embedding.onnx"):
            os.replace(root / name, directory / name)


def parse_turns(output: str) -> list[dict]:
    turns = []
    for line in output.splitlines():
        match = TURN_PATTERN.fullmatch(line.strip())
        if match:
            start, end = float(match[1]), float(match[2])
            if end > start:
                turns.append({"start": start, "end": end, "speaker": match[3],
                              "confidence": float(match[4]) if match[4] and match[4] != "n/a" else None})
    # Cluster indices carry no identity/order semantics. Number speakers by
    # their first appearance, consistently for this entire recording.
    mapping = {}
    for turn in sorted(turns, key=lambda item: item["start"]):
        mapping.setdefault(turn["speaker"], f"S{len(mapping) + 1}")
        turn["speaker"] = mapping[turn["speaker"]]
    return sorted(turns, key=lambda item: item["start"])


def assign_speakers(segments: list[dict], turns: list[dict]) -> list[dict]:
    assigned = []
    for segment in segments:
        value = dict(segment)
        value.pop("speaker", None)
        votes: dict[str, float] = {}
        for turn in turns:
            overlap = min(segment["end"], turn["end"]) - max(segment["start"], turn["start"])
            if overlap > 0:
                votes[turn["speaker"]] = votes.get(turn["speaker"], 0.0) + overlap
        ranked = sorted(votes, key=votes.get, reverse=True)
        duration = max(0.0, segment["end"] - segment["start"])
        if (ranked and duration > 0 and votes[ranked[0]] / duration >= 0.5
                and votes[ranked[0]] / sum(votes.values()) >= 0.8):
            value["speaker"] = ranked[0]
            # This is temporal agreement, not a calibrated model confidence.
            value["speaker_overlap_ratio"] = min(1.0, votes[ranked[0]] / duration)
            value["speaker_status"] = "assigned"
        else:
            value["speaker_status"] = "ambiguous" if ranked else "no_speaker_evidence"
        assigned.append(value)
    return align_provider_speakers(assigned)


def align_provider_speakers(segments: list[dict]) -> list[dict]:
    """Resolve short/overlapping utterances using audio-verified chunk labels.

    Provider labels are local to each ASR request. Learn their correspondence
    from several clear utterances in that same request, never across chunks.
    """
    votes = defaultdict(Counter)
    counts = Counter()
    for segment in segments:
        if segment.get("speaker_chunk") is None or not segment.get("provider_speaker"):
            continue
        duration = segment["end"] - segment["start"]
        if (segment.get("speaker") and duration >= 1
                and segment.get("speaker_overlap_ratio", 0) >= 0.8):
            key = (segment["speaker_chunk"], segment["provider_speaker"])
            votes[key][segment["speaker"]] += min(duration, 12)
            counts[key] += 1
    mapping = {}
    for key, scores in votes.items():
        best = max(scores, key=scores.get)
        if counts[key] >= 3 and sum(scores.values()) >= 6 and scores[best] / sum(scores.values()) >= 0.9:
            mapping[key] = best
    # Two distinct provider voices must not collapse onto one audio cluster.
    collisions = Counter((chunk, label) for (chunk, _), label in mapping.items())
    result = []
    for segment in segments:
        value = dict(segment)
        key = (value.get("speaker_chunk"), value.get("provider_speaker"))
        label = mapping.get(key)
        # A listener's brief reply can overlap a longer turn. Once its API
        # voice is anchored to the recording, do not attribute that reply to
        # the longer speaker merely because their time windows overlap.
        if (label and collisions[(key[0], label)] == 1
                and (not value.get("speaker") or value["end"] - value["start"] < 2)):
            if value.get("speaker") and value["speaker"] != label:
                value["speaker_audio_label"] = value["speaker"]
            value["speaker"] = label
            value["speaker_status"] = "assigned"
            value["speaker_assignment_source"] = "audio_verified_provider_label"
        result.append(value)
    return result


class LocalDiarizer:
    def __init__(self, app_data: Path, ffmpeg: str, *, num_speakers: int = 0, language: str = "zh"):
        self.app_data = app_data
        self.ffmpeg = ffmpeg
        self.num_speakers = num_speakers
        # The Chinese embedding model separates Chinese speakers well with a
        # permissive threshold. English speech needs a stricter threshold or
        # distinct voices collapse into one cluster.
        self.cluster_threshold = 1.0 if language.lower().startswith("zh") else 0.7

    def _command(self, directory: Path) -> list[str]:
        command = [str(runtime_executable(self.ffmpeg)),
                   f"--segmentation.pyannote-model={directory / 'segmentation.onnx'}",
                   f"--embedding.model={directory / 'embedding.onnx'}",
                   "--segmentation.num-threads=2", "--embedding.num-threads=2",
                   "--segmentation.pyannote-window-shift-ratio=0.5",
                   f"--clustering.cluster-threshold={self.cluster_threshold}",
                   "--clustering.compute-confidence=true"]
        if self.num_speakers:
            command.append(f"--clustering.num-clusters={self.num_speakers}")
        return command

    def apply(self, audio_path: Path, result: dict) -> dict:
        readiness = status(self.app_data, self.ffmpeg)
        processing = result["processing"]
        if not all(readiness[key] for key in ("runtime_ready", "models_ready")):
            processing.setdefault("diarization_warnings", []).append("local_diarization_not_installed")
            return result
        directory = model_directory(self.app_data)
        with tempfile.TemporaryDirectory(prefix="plugscribe-diarization-") as temporary:
            wav = Path(temporary) / "audio.wav"
            subprocess.run([self.ffmpeg, "-v", "error", "-nostdin", "-y", "-i", str(audio_path),
                            "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(wav)],
                           check=True, capture_output=True)
            command = self._command(directory)
            output = subprocess.run(command + [str(wav)], check=True, capture_output=True, text=True)
            turns = parse_turns(output.stdout)
            from .voiceprints import Voiceprints
            voices = Voiceprints(self.app_data)
            voice_error = False
            try:
                vectors = voices.extract(wav, turns, result["content_hash"], self.ffmpeg)
                identities = voices.identify(vectors)
            except (OSError, ValueError, KeyError, subprocess.SubprocessError):
                vectors, identities, voice_error = {}, {}, True
        if not turns and result["segments"]:
            raise RuntimeError("本机说话人分离没有检测到语音，请检查音频或关闭本机说话人分离后重试")
        result["segments"] = assign_speakers(result["segments"], turns)
        result["speaker_turns"] = turns
        processing.update({"diarization_engine": "sherpa-onnx", "diarization_model": MODEL_ID,
                           "diarization_scope": "recording", "speaker_score_type": "silhouette_coefficient", "speaker_count_source": "global_audio_clustering",
                           "requested_n_speakers": self.num_speakers or None,
                           "n_speakers": len({turn["speaker"] for turn in turns}),
                           "n_speaker_labels": len({s["speaker"] for s in result["segments"] if s.get("speaker")}),
                           "speaker_identity_verified": False,
                           "diarization_warnings": ["ambiguous_speaker_segments"] if any(
                               not s.get("speaker") for s in result["segments"]) else []})
        processing["voiceprint_labels"] = list(vectors)
        processing["speaker_identification"] = identities
        if voice_error:
            processing["diarization_warnings"].append("voiceprint_identification_failed")
        from .speakers import edit_speaker
        for label, match in identities.items():
            if any(s.get("speaker") == label for s in result["segments"]):
                result = edit_speaker(result, label, name=match["name"])
        if identities:
            processing = result["processing"]
            processing["speaker_name_source"] = "local_voiceprint_match"
            processing.pop("speaker_labels_edited", None)
        return result

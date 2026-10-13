"""Local voiceprints enrolled by users; never learn from automatic matches."""
from __future__ import annotations

import json
import math
import subprocess
import sys
import threading
import uuid
from pathlib import Path

from .diarization import EMBEDDING_SHA256, model_directory, runtime_executable
from .util import atomic_write_json

MIN_SIMILARITY = 0.75
MIN_MARGIN = 0.10
LOCK = threading.RLock()


def normalize(vector: list) -> list[float]:
    norm = math.sqrt(sum(v * v for v in vector))
    if not norm or not math.isfinite(norm):
        raise ValueError("声纹特征无效")
    return [v / norm for v in vector]


def similarity(a: list, b: list) -> float:
    if len(a) != len(b):
        return -1.0
    return sum(x * y for x, y in zip(a, b))


def clean_windows(turns: list[dict]) -> dict:
    candidates = {}
    for turn in turns:
        start, end = turn["start"] + 0.25, turn["end"] - 0.25
        if end - start < 6:
            continue
        if any(other["speaker"] != turn["speaker"] and
               min(end, other["end"]) > max(start, other["start"]) for other in turns):
            continue
        candidates.setdefault(turn["speaker"], []).append((start, min(end, start + 12)))
    result = {}
    for label, windows in candidates.items():
        chosen = []
        for window in sorted(windows, key=lambda item: item[1] - item[0], reverse=True):
            if all(abs(window[0] - old[0]) >= 15 for old in chosen):
                chosen.append(window)
            if len(chosen) == 3:
                result[label] = chosen
                break
    return result


def consistent(vectors: list) -> bool:
    return len(vectors) >= 3 and all(similarity(a, b) >= 0.60 for i, a in enumerate(vectors) for b in vectors[i + 1:])


class Voiceprints:
    def __init__(self, app_data: Path):
        self.root = app_data / "voiceprints"
        self.registry = self.root / "profiles.json"

    def _read(self) -> dict:
        if not self.registry.exists():
            return {"embedding_model": EMBEDDING_SHA256, "profiles": []}
        data = json.loads(self.registry.read_text(encoding="utf-8"))
        if data.get("embedding_model") != EMBEDDING_SHA256:
            raise ValueError("声纹档案模型不匹配，请重新建档")
        return data

    def list(self) -> list[dict]:
        with LOCK:
            return [{"id": p["id"], "name": p["name"], "recordings": len(p["samples"])} for p in self._read()["profiles"]]

    def remove(self, profile_id: str) -> None:
        with LOCK:
            data = self._read()
            data["profiles"] = [p for p in data["profiles"] if p["id"] != profile_id]
            self.root.mkdir(parents=True, exist_ok=True)
            self.root.chmod(0o700)
            atomic_write_json(self.registry, data)

    def cache_path(self, content_hash: str) -> Path:
        if len(content_hash) != 64 or any(c not in "0123456789abcdef" for c in content_hash):
            raise ValueError("录音内容标识无效")
        return self.root / "recordings" / f"{content_hash}.json"

    def extract(self, wav: Path, turns: list, content_hash: str, ffmpeg: str) -> dict:
        runtime = runtime_executable(ffmpeg)
        library = runtime.parent.parent / "lib/libsherpa-onnx-c-api.dylib" if runtime else None
        windows = clean_windows(turns)
        if not library or not library.is_file() or not windows:
            return {}
        output = subprocess.run([sys.executable, "-m", "plugscribe.speaker_embedding", str(library),
                                 str(model_directory(self.root.parent) / "embedding.onnx"), str(wav),
                                 json.dumps(windows)], check=True, capture_output=True, text=True, timeout=90)
        vectors = {label: [normalize(v) for v in items] for label, items in json.loads(output.stdout).items()}
        vectors = {label: items for label, items in vectors.items() if consistent(items)}
        path = self.cache_path(content_hash)
        path.parent.mkdir(parents=True, exist_ok=True)
        self.root.chmod(0o700)
        atomic_write_json(path, {"embedding_model": EMBEDDING_SHA256, "vectors": vectors})
        return vectors

    def enroll(self, payload: dict, label: str) -> str:
        name = payload.get("speaker_names", {}).get(label)
        if not name:
            raise ValueError("请先为这个说话人填写名字")
        cache = json.loads(self.cache_path(payload["content_hash"]).read_text(encoding="utf-8"))
        if cache.get("embedding_model") != EMBEDDING_SHA256:
            raise ValueError("声纹模型已变更，请重新处理录音")
        origins = {str(s.get("original_speaker") or label) for s in payload["segments"] if s.get("speaker") == label}
        vectors = [v for origin in origins for v in cache["vectors"].get(origin, [])]
        if not consistent(vectors):
            raise ValueError("清晰发言不足或声音混合，无法记住此人的声音")
        with LOCK:
            data = self._read()
            profile = next((p for p in data["profiles"] if p["name"] == name), None)
            if profile is None:
                profile = {"id": uuid.uuid4().hex, "name": name, "samples": []}
                data["profiles"].append(profile)
            elif profile["samples"] and max(similarity(a, b) for a in vectors for sample in profile["samples"] for b in sample["vectors"]) < 0.60:
                raise ValueError("已有同名档案的声音差异较大，请核实身份或使用不同名字")
            profile["samples"] = [s for s in profile["samples"] if s["content_hash"] != payload["content_hash"]]
            profile["samples"].append({"content_hash": payload["content_hash"], "vectors": vectors[:6]})
            profile["samples"] = profile["samples"][-4:]
            self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
            self.root.chmod(0o700)
            atomic_write_json(self.registry, data)
            return profile["id"]

    def identify(self, vectors: dict) -> dict:
        with LOCK:
            profiles = self._read()["profiles"]
        matches = {}
        for label, samples in vectors.items():
            candidates = []
            for profile in profiles:
                references = [v for s in profile["samples"] for v in s["vectors"]]
                scores = [max((similarity(v, r) for r in references), default=-1) for v in samples]
                # All three clean excerpts must agree, not just the best excerpt.
                candidates.append((min(scores), profile))
            candidates.sort(key=lambda item: item[0], reverse=True)
            if candidates and candidates[0][0] >= MIN_SIMILARITY and (
                    len(candidates) == 1 or candidates[0][0] - candidates[1][0] >= MIN_MARGIN):
                score, profile = candidates[0]
                matches[label] = {"profile_id": profile["id"], "name": profile["name"], "similarity": round(score, 4)}
        return matches

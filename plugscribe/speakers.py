"""User corrections to speaker labels within one recording."""
from __future__ import annotations

from copy import deepcopy


def edit_speaker(payload: dict, speaker: str, *, name: str | None = None,
                 target: str | None = None) -> dict:
    labels = {str(item["speaker"]) for item in payload.get("segments", []) if item.get("speaker")}
    if speaker not in labels:
        raise ValueError("找不到这个说话人，请刷新录音详情")
    if (name is None) == (target is None):
        raise ValueError("请填写名字或选择已有说话人")
    if name is not None:
        if not isinstance(name, str) or not name.strip() or len(name.strip()) > 40 or any(ord(c) < 32 for c in name):
            raise ValueError("说话人名字需为 1–40 个字符，不能包含换行")
        name = name.strip()
    if target is not None and target not in labels:
        raise ValueError("目标说话人不存在，请刷新录音详情")
    result = deepcopy(payload)
    names = result.setdefault("speaker_names", {})
    if name is not None:
        # Naming two labels alike means the user considers them one person.
        target = next((label for label in labels if label != speaker and names.get(label) == name), None)
    if target is not None and target != speaker:
        for item in result.get("segments", []) + result.get("speaker_turns", []):
            if str(item.get("speaker")) == speaker:
                item.setdefault("original_speaker", speaker)
                item["speaker"] = target
        names.pop(speaker, None)
        labels.remove(speaker)
    elif name is not None:
        names[speaker] = name
    processing = result.setdefault("processing", {})
    processing["speaker_labels_edited"] = True
    processing["n_speaker_labels"] = len(labels)
    # Keep the model's estimate separate from the user's label correction.
    # A recording-wide rename does not verify every utterance's attribution.
    return result

"""AI topic-title generation, independent from the transcription state machine."""

from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Protocol

from .credentials import CredentialStore, development_credential_store
from .db import Database
from .util import now_iso


PROMPT_VERSION = "m4-title-v1"
DEFAULT_MODEL = "deepseek-flash"
DEFAULT_ENDPOINT = "https://api.deepseek.com/chat/completions"


class TitleGenerationError(RuntimeError):
    pass


@dataclass(frozen=True)
class TitleResult:
    title: str
    confidence: float | None = None


class TitleGenerator(Protocol):
    provider: str
    model: str
    prompt_version: str

    def generate(self, *, filename: str, recorded_at: str | None, transcript: str) -> TitleResult: ...


def sample_transcript(text: str, *, head: int = 6000, middle: int = 3000, tail: int = 3000) -> str:
    compact = re.sub(r"\s+", " ", text or "").strip()
    if len(compact) <= head + middle + tail:
        return compact
    center = max(0, (len(compact) - middle) // 2)
    sampled = compact[:head] + " " + compact[center:center + middle] + " " + compact[-tail:]
    return re.sub(r"\s+", " ", sampled).strip()


def normalize_title(value: Any) -> str:
    if not isinstance(value, str):
        raise TitleGenerationError("标题不是字符串")
    title = value.strip().strip("\"'`“”‘’《》[]（）(){}")
    title = re.sub(r"[\r\n\t]+", " ", title)
    title = re.sub(r"\s+", " ", title).strip(" 。.!！？?;；,，、:：-—_")
    title = re.sub(r"^关于\s*", "", title)
    if not title or len(title) < 8 or len(title) > 22:
        raise TitleGenerationError("标题长度必须为 8–22 个字符")
    if any(ch in title for ch in "\n\r\"“”‘’"):
        raise TitleGenerationError("标题包含不允许的引号或换行")
    return title


def parse_title_json(payload: str | bytes | dict[str, Any]) -> TitleResult:
    try:
        value = payload if isinstance(payload, dict) else json.loads(payload)
    except (TypeError, ValueError, json.JSONDecodeError) as error:
        raise TitleGenerationError("标题响应不是合法 JSON") from error
    if not isinstance(value, dict):
        raise TitleGenerationError("标题响应必须是 JSON 对象")
    title = normalize_title(value.get("title"))
    confidence = value.get("confidence")
    if confidence is not None:
        try:
            confidence = max(0.0, min(1.0, float(confidence)))
        except (TypeError, ValueError) as error:
            raise TitleGenerationError("confidence 无效") from error
    return TitleResult(title=title, confidence=confidence)


class DeepSeekTitleGenerator:
    provider = "deepseek"

    def __init__(self, credential_store: CredentialStore, *, model: str = DEFAULT_MODEL,
                 endpoint: str = DEFAULT_ENDPOINT, timeout: float = 30.0,
                 max_retries: int = 2,
                 opener: Callable[..., Any] | None = None,
                 prompt_version: str = PROMPT_VERSION):
        self.credential_store = credential_store
        self.model = model or DEFAULT_MODEL
        self.endpoint = endpoint
        self.timeout = timeout
        self.max_retries = max(0, max_retries)
        self._opener = opener or urllib.request.urlopen
        self.prompt_version = prompt_version

    def _prompt(self, *, filename: str, recorded_at: str | None, transcript: str) -> str:
        return (
            "请根据录音转录内容生成一个简短、具体、可检索的中文主题标题。\n"
            "只输出 JSON，不要 Markdown，格式严格为 {\"title\":\"…\",\"confidence\":0.0}。\n"
            "标题要求：8-22 个字符；具体名词短语；不含日期、文件名、句号、引号；"
            "不要以‘关于’开头；不要虚构人名或结论。\n"
            f"原始文件名：{filename}\n录音日期：{recorded_at or '未知'}\n转录采样：{sample_transcript(transcript)}"
        )

    def generate(self, *, filename: str, recorded_at: str | None, transcript: str) -> TitleResult:
        text = (transcript or "").strip()
        if len(text) < 20:
            raise TitleGenerationError("转录文本过短，不请求标题服务")
        api_key = self.credential_store.get("deepseek")
        if not api_key:
            raise TitleGenerationError("尚未配置 DeepSeek API Key")
        body = json.dumps({
            "model": self.model,
            "messages": [{"role": "user", "content": self._prompt(filename=filename, recorded_at=recorded_at, transcript=text)}],
            "response_format": {"type": "json_object"},
            "thinking": {"type": "disabled"},
            "temperature": 0.2,
            "max_tokens": 128,
        }, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(self.endpoint, data=body, method="POST", headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        })
        last_error: Exception | None = None
        for attempt in range(self.max_retries + 1):
            try:
                with self._opener(request, timeout=self.timeout) as response:
                    status = int(getattr(response, "status", 200))
                    raw = response.read()
                if status == 429 or status >= 500:
                    raise urllib.error.HTTPError(self.endpoint, status, "temporary", None, None)
                if status >= 400:
                    raise TitleGenerationError(f"DeepSeek 请求失败（HTTP {status}）")
                envelope = json.loads(raw)
                content = envelope.get("choices", [{}])[0].get("message", {}).get("content")
                if not content:
                    raise TitleGenerationError("DeepSeek 返回空内容")
                return parse_title_json(content)
            except urllib.error.HTTPError as error:
                last_error = error
                if error.code not in {429, 500, 502, 503, 504} or attempt >= self.max_retries:
                    raise TitleGenerationError(f"DeepSeek 请求失败（HTTP {error.code}）") from error
            except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError, TitleGenerationError) as error:
                last_error = error
                if isinstance(error, TitleGenerationError) and "请求失败" not in str(error):
                    raise
                if attempt >= self.max_retries:
                    raise TitleGenerationError(str(error) or "DeepSeek 请求失败") from error
            time.sleep(min(2 ** attempt, 4))
        raise TitleGenerationError(str(last_error) if last_error else "DeepSeek 请求失败")


class TitleService:
    """Persistence/idempotency boundary for title generation."""

    def __init__(self, database: Database, generator: TitleGenerator | None = None):
        self.db = database
        self.generator = generator

    @staticmethod
    def _transcript(task: Any) -> str:
        path = task["result_path"]
        if not path or not Path(path).is_file():
            return ""
        try:
            value = json.loads(Path(path).read_text(encoding="utf-8"))
            return str(value.get("text") or "")
        except (OSError, ValueError, TypeError):
            return ""

    def generate_for_task(self, task_id: str, *, force: bool = False) -> dict[str, Any]:
        task = self.db.task_by_id(task_id)
        if task is None:
            raise KeyError(f"找不到录音 {task_id}")
        if str(task["stage"]) not in {"completed", "no_speech"}:
            raise TitleGenerationError("转录尚未完成")
        if self.generator is None:
            raise TitleGenerationError("标题服务未启用")
        text = self._transcript(task)
        if len(text.strip()) < 20:
            self.db.upsert_title(task_id, {"title": Path(task["original_filename"]).stem,
                                            "source": "fallback", "status": "disabled",
                                            "transcript_hash": task["transcript_hash"], "last_error": "转录文本过短"})
            return {"task_id": task_id, "status": "disabled", "title": Path(task["original_filename"]).stem}
        existing = self.db.title_for_task(task_id)
        if existing and existing["source"] == "manual" and not force:
            return {"task_id": task_id, "status": existing["status"], "title": existing["title"], "source": "manual"}
        if existing and not force and existing["status"] == "succeeded" and existing["transcript_hash"] == task["transcript_hash"] and existing["provider"] == self.generator.provider and existing["model"] == self.generator.model and existing["prompt_version"] == self.generator.prompt_version:
            return {"task_id": task_id, "status": existing["status"], "title": existing["title"], "source": existing["source"]}
        self.db.upsert_title(task_id, {"status": "generating", "source": "llm", "provider": self.generator.provider,
                                       "model": self.generator.model, "prompt_version": self.generator.prompt_version,
                                       "transcript_hash": task["transcript_hash"], "last_error": None})
        try:
            result = self.generator.generate(filename=task["original_filename"], recorded_at=task["source_mtime"], transcript=text)
        except Exception as error:
            self.db.upsert_title(task_id, {"status": "failed", "source": "llm", "last_error": str(error)[:800]})
            return {"task_id": task_id, "status": "failed", "error": str(error)[:800]}
        self.db.upsert_title(task_id, {"title": result.title, "source": "llm", "status": "succeeded",
                                       "provider": self.generator.provider, "model": self.generator.model,
                                       "prompt_version": self.generator.prompt_version,
                                       "transcript_hash": task["transcript_hash"], "confidence": result.confidence,
                                       "last_error": None, "generated_at": now_iso()})
        return {"task_id": task_id, "status": "succeeded", "title": result.title, "source": "llm"}

    def set_manual_title(self, task_id: str, title: str) -> dict[str, Any]:
        normalized = normalize_title(title)
        task = self.db.task_by_id(task_id)
        if task is None:
            raise KeyError(f"找不到录音 {task_id}")
        self.db.upsert_title(task_id, {"title": normalized, "source": "manual", "status": "succeeded",
                                       "transcript_hash": task["transcript_hash"], "edited_at": now_iso(),
                                       "last_error": None})
        return {"task_id": task_id, "title": normalized, "source": "manual", "status": "succeeded"}

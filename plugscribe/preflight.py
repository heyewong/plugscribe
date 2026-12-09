from __future__ import annotations

import os
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .config import Config


@dataclass(frozen=True)
class Check:
    key: str
    label: str
    status: str
    message: str
    next_step: str = ""

    def to_dict(self) -> dict[str, str]:
        return {
            "key": self.key,
            "label": self.label,
            "status": self.status,
            "message": self.message,
            "next_step": self.next_step,
        }


def _inside(child: Path, parent: Path) -> bool:
    try:
        child.relative_to(parent)
        return True
    except ValueError:
        return False


def _executable(value: str) -> Path | None:
    candidate = Path(os.path.expanduser(os.path.expandvars(value)))
    if candidate.is_file() and os.access(candidate, os.X_OK):
        return candidate.resolve()
    found = shutil.which(value)
    return Path(found).resolve() if found and os.access(found, os.X_OK) else None


def _directory_check(key: str, label: str, path: Path, *, create: bool = True) -> Check:
    try:
        if create:
            path.mkdir(parents=True, exist_ok=True)
        if not path.is_dir():
            return Check(key, label, "error", f"不是目录：{path}", "请选择一个目录")
        if not os.access(path, os.R_OK | os.W_OK | os.X_OK):
            return Check(key, label, "error", f"目录不可读写：{path}", "检查目录权限")
        usage = shutil.disk_usage(path)
        free = usage.free / (1024**3)
        return Check(key, label, "ok", f"可用空间约 {free:.1f} GB：{path}")
    except OSError as error:
        return Check(key, label, "error", f"目录不可用：{error}", "请选择其他目录或检查权限")


def config_from_values(values: dict[str, Any], config_path: Path) -> Config:
    if not isinstance(values, dict):
        raise ValueError("设置必须是 JSON 对象")
    return Config.from_dict(values, base_dir=config_path.parent)


def run_preflight(
    values: dict[str, Any],
    config_path: Path,
    *,
    credential_store: Any | None = None,
    require_transcription_credentials: bool = True,
) -> dict[str, Any]:
    """Validate settings before they are written or activated.

    A missing source is deliberately a warning: a recorder can be unplugged
    while the app is configured. Tool/model failures remain blockers because
    saving a setup that can never process a recording is confusing.
    """
    try:
        config = config_from_values(values, config_path)
    except (ValueError, TypeError, OSError) as error:
        return {
            "ok": False,
            "config": None,
            "items": [Check("config", "配置格式", "error", str(error), "修正设置后再试").to_dict()],
        }

    source = config.source_dir.resolve()
    output = config.output_dir.resolve()
    app_data = config.app_data_dir.resolve()
    items: list[Check] = []
    dangerous_pairs = ((source, output, "来源目录不能包含输出目录，反之亦然"),
                       (source, app_data, "来源目录不能包含应用数据目录，反之亦然"),
                       (output, app_data, "输出目录和应用数据目录不能互相包含"))
    for left, right, message in dangerous_pairs:
        if _inside(left, right) or _inside(right, left):
            items.append(Check("path_boundary", "目录边界", "error", message, "请选择互不包含的目录"))
            break
    else:
        items.append(Check("path_boundary", "目录边界", "ok", "来源、输出和应用数据目录边界安全"))

    if source.exists() and not source.is_dir():
        items.append(Check("source", "录音来源", "error", f"不是目录：{source}", "请选择设备的录音文件夹"))
    elif source.is_dir():
        try:
            readable = os.access(source, os.R_OK | os.X_OK)
        except OSError:
            readable = False
        items.append(Check("source", "录音来源", "ok" if readable else "error",
                           f"来源目录可访问：{source}" if readable else f"来源目录不可访问：{source}",
                           "检查目录权限" if not readable else ""))
    else:
        items.append(Check("source", "录音来源", "warning", f"设备当前未连接：{source}",
                           "插入设备后应用会自动等待并扫描"))

    items.append(_directory_check("output", "输出目录", output))
    items.append(_directory_check("app_data", "应用数据", app_data))

    ffmpeg_executable = _executable(config.ffmpeg)
    items.append(Check(
        "ffmpeg", "FFmpeg", "ok" if ffmpeg_executable else "error",
        f"已找到：{ffmpeg_executable}" if ffmpeg_executable else f"找不到可执行文件：{config.ffmpeg}",
        "安装 FFmpeg，或填写可执行文件的完整路径" if not ffmpeg_executable else "",
    ))

    if config.transcription_provider == "minimax":
        ffprobe_executable = None
        ffmpeg_path = _executable(config.ffmpeg)
        if ffmpeg_path:
            sibling = ffmpeg_path.with_name("ffprobe.exe" if os.name == "nt" else "ffprobe")
            if sibling.is_file() and os.access(sibling, os.X_OK):
                ffprobe_executable = str(sibling.resolve())
        if not ffprobe_executable:
            ffprobe_executable = shutil.which("ffprobe")
        items.append(Check(
            "ffprobe", "音频时长检测", "ok" if ffprobe_executable else "error",
            f"已找到 ffprobe：{ffprobe_executable}" if ffprobe_executable else "找不到 ffprobe，无法计算长录音切片窗口",
            "安装 FFmpeg（需包含 ffprobe）" if not ffprobe_executable else "",
        ))

    if config.transcription_provider == "local":
        executable = _executable(config.whisper_cli)
        items.append(Check(
            "whisper_cli", "本机 Whisper", "ok" if executable else "error",
            f"已找到：{executable}" if executable else f"找不到可执行文件：{config.whisper_cli}",
            "安装 whisper.cpp，或填写可执行文件的完整路径" if not executable else "",
        ))
    else:
        is_stt_hub = config.minimax_endpoint_profile == "stt-hub"
        key_file = config.stt_hub_api_key_file if is_stt_hub else config.minimax_api_key_file
        stored_key = False
        if credential_store is not None:
            try:
                stored_key = bool(credential_store.get("stt-hub" if is_stt_hub else "minimax"))
            except (OSError, PermissionError, ValueError):
                pass
        key_ok = stored_key
        if not key_ok:
            key_ok = bool(key_file and key_file.is_file() and os.access(key_file, os.R_OK) and key_file.stat().st_size > 0)
        key_label = "stt-hub Token" if is_stt_hub else "MiniMax API Key"
        key_status = "ok" if key_ok else ("error" if require_transcription_credentials else "warning")
        items.append(Check(
            "stt_hub_api_key" if is_stt_hub else "minimax_api_key", key_label, key_status,
            f"{key_label} 已安全配置" if stored_key else (f"{key_label} 文件可读取且未写入配置" if key_ok else f"{key_label} 文件不存在、为空或不可读"),
            f"请在设置中输入并保存 {key_label}；配置前自动转录会失败" if not key_ok else "",
        ))
        model_label = "stt-hub 模型" if is_stt_hub else "MiniMax 模型"
        items.append(Check("minimax_model", model_label, "ok", f"使用 {config.minimax_model}"))

    if config.transcription_provider == "local":
        model_ok = config.model_path.is_file() and os.access(config.model_path, os.R_OK)
        items.append(Check("model", "本地模型", "ok" if model_ok else "error",
                           f"模型可读取：{config.model_path}" if model_ok else f"模型不存在或不可读：{config.model_path}",
                           "准备本地模型后在设置中填写路径" if not model_ok else ""))
    else:
        remote_label = "STT Hub" if config.minimax_endpoint_profile == "stt-hub" else "MiniMax"
        items.append(Check("model", "本地模型", "ok", f"当前使用远程转录（{remote_label}），不需要本地模型"))

    errors = [item for item in items if item.status == "error"]
    return {
        "ok": not errors,
        "config": config.to_dict() if not errors else None,
        "items": [item.to_dict() for item in items],
    }

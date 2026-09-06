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


def run_preflight(values: dict[str, Any], config_path: Path) -> dict[str, Any]:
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

    for key, label, value in (("ffmpeg", "FFmpeg", config.ffmpeg), ("whisper_cli", "whisper-cli", config.whisper_cli)):
        executable = _executable(value)
        items.append(Check(key, label, "ok" if executable else "error",
                           f"已找到：{executable}" if executable else f"找不到可执行文件：{value}",
                           "安装对应工具，或填写可执行文件的完整路径" if not executable else ""))

    model_ok = config.model_path.is_file() and os.access(config.model_path, os.R_OK)
    items.append(Check("model", "转录模型", "ok" if model_ok else "error",
                       f"模型可读取：{config.model_path}" if model_ok else f"模型不存在或不可读：{config.model_path}",
                       "准备本地模型后在设置中填写路径；应用不会自动下载模型" if not model_ok else ""))

    errors = [item for item in items if item.status == "error"]
    return {
        "ok": not errors,
        "config": config.to_dict() if not errors else None,
        "items": [item.to_dict() for item in items],
    }

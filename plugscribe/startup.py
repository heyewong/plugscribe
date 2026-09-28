from __future__ import annotations

import os
import plistlib
import subprocess
import sys
from pathlib import Path
from typing import Any

from .util import atomic_write_bytes


LABEL = "com.plugscribe.app"
WINDOWS_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def _windows_shell_exe() -> str | None:
    value = os.environ.get("PLUGSCRIBE_DESKTOP_EXE", "").strip()
    return value or None


def plist_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"


def _own_plist(path: Path) -> bool:
    try:
        with path.open("rb") as handle:
            value = plistlib.load(handle)
        args = value.get("ProgramArguments") or []
        return value.get("Label") == LABEL and any(str(arg) == "plugscribe" for arg in args)
    except (OSError, plistlib.InvalidFileException, ValueError):
        return False


def enabled() -> bool:
    if os.name == "nt":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, WINDOWS_RUN_KEY) as key:
                winreg.QueryValueEx(key, "PlugScribe")
                return True
        except (OSError, ImportError):
            return False
    return _own_plist(plist_path())


def _launchctl(*args: str) -> str | None:
    if not shutil_which("launchctl"):
        return None
    result = subprocess.run(["launchctl", *args], check=False, capture_output=True, text=True)
    if result.returncode == 0:
        return None
    return (result.stderr or result.stdout).strip()[-800:] or f"launchctl 退出码 {result.returncode}"


def shutil_which(value: str) -> str | None:
    import shutil

    return shutil.which(value)


def set_enabled(value: bool, *, config_path: Path, app_data_dir: Path | None = None) -> dict[str, Any]:
    if os.name == "nt":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, WINDOWS_RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
                if not value:
                    try:
                        winreg.DeleteValue(key, "PlugScribe")
                    except FileNotFoundError:
                        pass
                else:
                    exe = _windows_shell_exe()
                    if not exe:
                        return {"accepted": False, "enabled": False, "action_id": None, "task_id": None,
                                "message": "无法启用登录时启动：未配置桌面 Shell", "error": "请设置 PLUGSCRIBE_DESKTOP_EXE"}
                    command = f'"{exe}" --config "{config_path.resolve()}"'
                    winreg.SetValueEx(key, "PlugScribe", 0, winreg.REG_SZ, command)
            return {"accepted": True, "enabled": value, "action_id": None, "task_id": None,
                    "message": "已开启登录时启动" if value else "已关闭登录时启动", "error": None}
        except (OSError, ImportError) as error:
            return {"accepted": False, "enabled": enabled(), "action_id": None, "task_id": None,
                    "message": "登录时启动设置失败", "error": str(error)}
    target = plist_path()
    if value:
        target.parent.mkdir(parents=True, exist_ok=True)
        log_dir = (app_data_dir or target.parent / "PlugScribe") / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        plist = {
            "Label": LABEL,
            "ProgramArguments": [sys.executable, "-m", "plugscribe", "app", "--config", str(config_path.resolve())],
            # LaunchAgents do not inherit the shell's current directory. The
            # project is intentionally runnable from source, so make the
            # package import location explicit for login-start launches.
            "WorkingDirectory": str(config_path.resolve().parent),
            "RunAtLoad": True,
            "KeepAlive": True,
            "StandardOutPath": str(log_dir / "app.stdout.log"),
            "StandardErrorPath": str(log_dir / "app.stderr.log"),
        }
        atomic_write_bytes(target, plistlib.dumps(plist, fmt=plistlib.FMT_XML, sort_keys=False))
        launch_error = _launchctl("bootstrap", f"gui/{os.getuid()}", str(target))
        return {
            "accepted": True, "action_id": None, "task_id": None,
            "message": "已开启登录时启动" if not launch_error else "已保存登录启动，但本次加载失败",
            "error": launch_error, "enabled": True,
        }

    if target.exists() and not _own_plist(target):
        return {"accepted": False, "action_id": None, "task_id": None, "message": "未修改其他启动项", "error": "目标文件不是 PlugScribe 自己创建的条目", "enabled": False}
    launch_error = None
    if target.exists():
        launch_error = _launchctl("bootout", f"gui/{os.getuid()}/{LABEL}")
        target.unlink()
    return {
        "accepted": True, "action_id": None, "task_id": None,
        "message": "已关闭登录时启动" if not launch_error else "已关闭登录时启动，但本次卸载失败",
        "error": launch_error, "enabled": False,
    }

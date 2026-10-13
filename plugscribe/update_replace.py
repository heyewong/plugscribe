"""macOS in-place update: stage a verified app bundle and swap it with rollback.

Guardrails (see ``docs/product/UPDATE_MANIFEST.md``):

- the caller only reaches this after the manifest signature is ``verified`` and
  the DMG's ``size``/``sha256`` matched the manifest;
- the DMG is mounted read-only and the app is copied to a staging path on the
  same volume as the target, so the swap is a rename, not a copy;
- the running app is replaced by a detached helper that waits for the current
  process to exit, swaps the bundle, relaunches, and **rolls back** if the new
  app does not come up; the old bundle is only deleted after success;
- user data lives outside the bundle, so it is never touched. The helper does
  not add or remove the quarantine attribute.
"""

from __future__ import annotations

import json
import os
import plistlib
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable

from .util import atomic_write_json

DEFAULT_BINARY_KEY = "CFBundleExecutable"
HELPER_NAME = "plugscribe-swap.sh"
MARKER_NAME = "pending-swap.json"


class ReplaceError(RuntimeError):
    """Raised when the app cannot be staged or swapped safely."""


def running_app_bundle() -> Path | None:
    """The ``.app`` bundle this process runs from, or None outside a bundle."""
    for parent in Path(__file__).resolve().parents:
        if parent.suffix == ".app":
            return parent
    return None


def pending_marker_path(app_data_dir: Path) -> Path:
    return Path(app_data_dir) / "updates" / MARKER_NAME


def write_pending_marker(app_data_dir: Path, *, version: str, staged: str, pid: int) -> Path:
    marker = pending_marker_path(app_data_dir)
    atomic_write_json(marker, {"version": version, "staged": staged, "pid": pid, "created_at": time.time()})
    return marker


def read_pending_marker(app_data_dir: Path) -> dict[str, Any] | None:
    marker = pending_marker_path(app_data_dir)
    try:
        value = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return value if isinstance(value, dict) else None


def clear_pending_marker(app_data_dir: Path) -> None:
    pending_marker_path(app_data_dir).unlink(missing_ok=True)


def supported(target_app: Path) -> bool:
    """True when in-place replacement can work on this host and target."""
    if sys.platform != "darwin":
        return False
    contents = Path(target_app) / "Contents"
    return contents.is_dir() and os.access(contents.parent.parent, os.W_OK)


def bundle_executable(app: Path) -> str:
    info = Path(app) / "Contents" / "Info.plist"
    try:
        with info.open("rb") as handle:
            value = plistlib.load(handle).get(DEFAULT_BINARY_KEY)
    except (OSError, plistlib.InvalidFileException) as error:
        raise ReplaceError(f"无法读取应用信息：{error}") from error
    if not isinstance(value, str) or not value:
        raise ReplaceError("应用缺少可执行文件名称")
    return value


def _run(command: list[str]) -> None:
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode != 0:
        raise ReplaceError(f"{command[0]} 失败：{result.stderr.strip() or result.stdout.strip()}")


def stage_app_from_dmg(
    dmg: Path,
    staging_root: Path,
    *,
    runner: Callable[[list[str]], None] = _run,
) -> Path:
    """Mount ``dmg`` read-only, copy the single ``.app`` out, detach."""
    staging_root = Path(staging_root)
    mount = staging_root / "mount"
    if mount.exists():
        shutil.rmtree(mount, ignore_errors=True)
    mount.mkdir(parents=True, exist_ok=True)
    runner(["hdiutil", "attach", "-nobrowse", "-readonly", "-mountpoint", str(mount), str(dmg)])
    try:
        apps = sorted(path for path in mount.iterdir() if path.suffix == ".app" and path.is_dir())
        if len(apps) != 1:
            raise ReplaceError("安装包中应当只有一个应用")
        staged = staging_root / apps[0].name
        if staged.exists():
            shutil.rmtree(staged)
        shutil.copytree(apps[0], staged, symlinks=True)
    finally:
        runner(["hdiutil", "detach", str(mount)])
        shutil.rmtree(mount, ignore_errors=True)
    if not (staged / "Contents" / "MacOS").is_dir():
        raise ReplaceError("更新的应用包不可用")
    return staged


def swap_script(target_app: Path, staged_app: Path, *, pid: int, marker: Path, suffix: str | None = None) -> str:
    """POSIX shell that replaces ``target_app`` once ``pid`` exits.

    ``pid`` is the native shell (launcher), which exits after the backend does;
    the pending-swap ``marker`` makes the shell quit instead of restarting the
    backend. Test seams read from the environment: ``PLUGSCRIBE_SWAP_LAUNCH``
    (default ``open``) and ``PLUGSCRIBE_SWAP_CHECK`` (default a ``pgrep`` on the
    bundle executable). ``PLUGSCRIBE_SWAP_WAIT`` bounds the relaunch check.
    """
    target = str(Path(target_app))
    staged = str(Path(staged_app))
    marker_value = str(Path(marker))
    suffix = suffix or str(int(time.time()))
    old = f"{target}.old-{suffix}"
    failed = f"{target}.failed-{suffix}"
    return f"""#!/bin/sh
# Generated by PlugScribe; replaces the app after the old process exits.
set -u
PID={pid}
TARGET={_quote(target)}
STAGED={_quote(staged)}
MARKER={_quote(marker_value)}
OLD={_quote(old)}
FAILED={_quote(failed)}
LAUNCH=${{PLUGSCRIBE_SWAP_LAUNCH:-open}}
CHECK=${{PLUGSCRIBE_SWAP_CHECK:-pgrep -f}}
WAIT=${{PLUGSCRIBE_SWAP_WAIT:-15}}

while kill -0 "$PID" 2>/dev/null; do sleep 1; done

mv "$TARGET" "$OLD" || exit 1
if ! mv "$STAGED" "$TARGET"; then
  mv "$OLD" "$TARGET"
  rm -f "$MARKER"
  "$LAUNCH" "$TARGET" >/dev/null 2>&1 || true
  exit 1
fi
rm -f "$MARKER"
"$LAUNCH" "$TARGET" >/dev/null 2>&1 || true

i=0
while [ "$i" -lt "$WAIT" ]; do
  if $CHECK "$TARGET" >/dev/null 2>&1; then
    rm -rf "$OLD"
    exit 0
  fi
  i=$((i + 1))
  sleep 1
done

mv "$TARGET" "$FAILED"
mv "$OLD" "$TARGET"
"$LAUNCH" "$TARGET" >/dev/null 2>&1 || true
exit 1
"""


def _quote(value: str) -> str:
    return "'" + value.replace("'", "'\\''") + "'"


def spawn_swap(script: str, directory: Path) -> Path:
    """Write the helper and start it detached; returns the script path."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / HELPER_NAME
    path.write_text(script, encoding="utf-8")
    path.chmod(0o700)
    subprocess.Popen(["/bin/sh", str(path)], start_new_session=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return path


def prepare_in_place_update(
    dmg: Path,
    *,
    target_app: Path,
    app_data_dir: Path,
    launcher_pid: int,
    version: str,
    stager: Callable[..., Path] = stage_app_from_dmg,
    spawner: Callable[[str, Path], Path] = spawn_swap,
) -> dict[str, str]:
    """Stage the verified DMG, record the pending swap, and start the helper."""
    app_data_dir = Path(app_data_dir)
    staging_root = app_data_dir / "updates" / "staged"
    staged = stager(Path(dmg), staging_root)
    marker = write_pending_marker(app_data_dir, version=version, staged=str(staged), pid=launcher_pid)
    script = swap_script(target_app, staged, pid=launcher_pid, marker=marker)
    helper = spawner(script, app_data_dir / "updates")
    return {"staged": str(staged), "marker": str(marker), "helper": str(helper)}

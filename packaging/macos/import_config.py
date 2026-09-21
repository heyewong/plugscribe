#!/usr/bin/env python3
"""Explicitly import a source checkout config into the macOS app location.

This is deliberately a user-invoked migration helper.  The packaged app never
calls it, never searches the repository for a config, and never moves the
SQLite database, recording copies, results, models, or credential material.
"""

from __future__ import annotations

import argparse
import json
import os
import tempfile
from pathlib import Path
from typing import Any


DEFAULT_TARGET = Path.home() / "Library/Application Support/PlugScribe/config.json"
_CREDENTIAL_FIELD_MARKERS = ("api_key", "apikey", "key_file")


def _without_credentials(value: Any, field_name: str = "") -> Any:
    """Remove credential values and credential-file references recursively."""
    if isinstance(value, dict):
        cleaned: dict[str, Any] = {}
        for key, item in value.items():
            normalized = str(key).lower().replace("-", "_")
            if any(marker in normalized for marker in _CREDENTIAL_FIELD_MARKERS):
                # Keep the config schema usable without carrying a secret or
                # a path to a source checkout's credential file.
                cleaned[key] = ""
            else:
                cleaned[key] = _without_credentials(item, normalized)
        return cleaned
    if isinstance(value, list):
        return [_without_credentials(item, field_name) for item in value]
    return value


def prepare_import(source: Path, target: Path, *, force: bool = False) -> dict[str, Any]:
    """Validate and return the safe config payload that would be imported."""
    if not source.is_file():
        raise FileNotFoundError(f"源配置不存在：{source}")
    if target.exists() and not force:
        raise FileExistsError(f"目标配置已存在；为避免覆盖请先备份或使用 --force：{target}")
    try:
        payload = json.loads(source.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise ValueError(f"源配置不是有效 JSON：{source}") from error
    if not isinstance(payload, dict):
        raise ValueError("源配置必须是 JSON 对象")
    result = _without_credentials(payload)
    result.setdefault("app_data_dir", str(Path.home() / "Library/Application Support/PlugScribe"))
    return result


def write_imported_config(source: Path, target: Path, *, force: bool = False) -> None:
    payload = prepare_import(source, target, force=force)
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(target.parent, 0o700)
    encoded = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    descriptor, temporary_name = tempfile.mkstemp(prefix=".config.", suffix=".tmp", dir=target.parent)
    try:
        temporary = Path(temporary_name)
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(encoded)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temporary, 0o600)
        os.replace(temporary, target)
    except BaseException:
        try:
            os.close(descriptor)
        except OSError:
            pass
        Path(temporary_name).unlink(missing_ok=True)
        raise
    os.chmod(target, 0o600)


def main() -> int:
    parser = argparse.ArgumentParser(description="将用户明确指定的旧配置导入 PlugScribe 安装版")
    parser.add_argument("source", type=Path, help="源码版 config.json 的完整路径")
    parser.add_argument("--target", type=Path, default=DEFAULT_TARGET)
    parser.add_argument("--force", action="store_true", help="确认覆盖目标配置；不会移动数据")
    parser.add_argument("--dry-run", action="store_true", help="只校验并显示将写入的字段")
    args = parser.parse_args()
    payload = prepare_import(args.source.expanduser().resolve(), args.target.expanduser().resolve(), force=args.force)
    if args.dry_run:
        print(json.dumps({"target": str(args.target.expanduser().resolve()), "fields": sorted(payload)}, ensure_ascii=False, indent=2))
        return 0
    write_imported_config(args.source.expanduser().resolve(), args.target.expanduser().resolve(), force=args.force)
    print(f"已导入配置：{args.target.expanduser().resolve()}（未移动录音库、数据库、模型或凭据）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

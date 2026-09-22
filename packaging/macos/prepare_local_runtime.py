#!/usr/bin/env python3
"""Build an arm64 relocatable runtime from Homebrew binaries.

This is intentionally explicit and local: it never downloads executables.
The resulting directory must still pass verify_local_runtime.sh and license
review before being used for a release build.
"""
from __future__ import annotations

import argparse
import re
import shutil
import subprocess
from pathlib import Path

TOOLS = ("ffmpeg", "ffprobe")
SYSTEM = ("/System/", "/usr/lib/", "/usr/bin/")
RUNTIME_NOTICE = """PlugScribe bundled local runtime provenance

FFmpeg
  Source: https://ffmpeg.org/releases/ffmpeg-8.1.2.tar.xz
  License: LGPL-2.1-or-later (built with --disable-gpl --disable-nonfree
  --disable-shared and no GPL/nonfree external libraries).

whisper.cpp
  Source: https://github.com/ggml-org/whisper.cpp/commit/307869af285d7f6f689ba100b3515e2d1b3feb05
  License: MIT; built with static CPU/Metal backends and no dynamic plugins.

Model (downloaded separately on first run)
  Source: https://huggingface.co/ggerganov/whisper.cpp
  Pinned revision: 0b364b566045a405be7225ee1e415a073e04da77
  File: ggml-base.bin; SHA-1: 465707469ff3a37a2b9b8d8f89f2f99de7299dac
  License: MIT. A clearly labelled third-party hf-mirror.com fallback may be
  used only when the official host is unavailable; the same SHA-1 is required.
"""


def deps(binary: Path) -> list[str]:
    rows = subprocess.check_output(["otool", "-L", str(binary)], text=True).splitlines()[1:]
    return [line.strip().split(" (", 1)[0] for line in rows]


def resolve_dependency(dependency: str) -> Path | None:
    if dependency.startswith("@rpath/"):
        name = dependency.removeprefix("@rpath/")
        for root in (Path("/opt/homebrew/opt/whisper-cpp/lib"), Path("/opt/homebrew/opt/ggml/lib")):
            candidate = root / name
            if candidate.is_file():
                return candidate
        return None
    if dependency.startswith("@loader_path"):
        return None
    return Path(dependency)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--license", type=Path, action="append", required=True)
    parser.add_argument("--whisper-cli", type=Path, required=True,
                        help="由固定 whisper.cpp 源码静态构建的 arm64 whisper-cli")
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    queue: list[Path] = []
    for name in TOOLS:
        source = Path("/opt/homebrew/bin") / name
        if not source.is_file():
            raise SystemExit(f"missing Homebrew tool: {source}")
        destination = output / name
        shutil.copy2(source, destination)
        queue.append(destination)
    whisper_source = args.whisper_cli.resolve()
    if not whisper_source.is_file():
        raise SystemExit(f"missing static whisper-cli: {whisper_source}")
    shutil.copy2(whisper_source, output / "whisper-cli")
    (output / "whisper-cli").chmod(0o755)
    queue.append(output / "whisper-cli")
    seen: set[Path] = set()
    while queue:
        current = queue.pop()
        if current in seen:
            continue
        seen.add(current)
        for dependency in deps(current):
            if dependency.startswith(SYSTEM) or dependency.startswith("@loader_path"):
                continue
            source = resolve_dependency(dependency)
            if source is None:
                continue
            if not source.is_file():
                raise SystemExit(f"unresolved non-system dylib: {dependency}")
            destination = output / source.name
            if not destination.exists():
                shutil.copy2(source, destination)
                queue.append(destination)
            subprocess.run(["install_name_tool", "-change", dependency, f"@loader_path/{source.name}", str(current)], check=True)
        if current.suffix == ".dylib":
            subprocess.run(["install_name_tool", "-id", f"@loader_path/{current.name}", str(current)], check=True)
    with (output / "LICENSES.txt").open("wb") as destination:
        for license_path in args.license:
            destination.write(f"\n===== {license_path.name} =====\n".encode())
            destination.write(license_path.read_bytes())
    (output / "RUNTIME_NOTICE.txt").write_text(RUNTIME_NOTICE, encoding="utf-8")
    print(f"prepared {len(list(output.iterdir()))} runtime files in {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

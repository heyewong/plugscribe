#!/usr/bin/env python3
"""Verify and stage pinned macOS runtime files from the runner cache."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
MANIFEST = Path(__file__).with_name("dependency_manifest.json")
DESTINATION = ROOT / "build" / "macos" / "local-runtime-candidate"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main() -> int:
    cache = Path(
        os.environ.get(
            "PLUGSCRIBE_MACOS_BUILD_DEPS",
            str(Path.home() / "plugscribe-build-deps" / "macos-runtime"),
        )
    ).expanduser().resolve()
    files = json.loads(MANIFEST.read_text(encoding="utf-8"))["files"]
    if DESTINATION.exists():
        shutil.rmtree(DESTINATION)
    DESTINATION.mkdir(parents=True)
    for name, expected in files.items():
        source = cache / name
        if not source.is_file():
            raise SystemExit(f"missing cached macOS dependency: {source}")
        actual = sha256_file(source)
        if actual.lower() != str(expected).lower():
            raise SystemExit(f"SHA256 mismatch for cached macOS dependency: {name}")
        destination = DESTINATION / name
        shutil.copy2(source, destination)
        if name in {"ffmpeg", "ffprobe", "whisper-cli"}:
            destination.chmod(0o755)
    subprocess.run(
        [str(Path(__file__).with_name("verify_local_runtime.sh")), str(DESTINATION)],
        cwd=ROOT,
        check=True,
    )
    print(f"verified and staged macOS build dependencies from {cache}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

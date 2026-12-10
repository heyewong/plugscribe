#!/usr/bin/env python3
"""Verify and stage pinned macOS runtime files from the runner cache."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]

DEFAULTS = {
    "arm64": {
        "manifest": "dependency_manifest.json",
        "cache_env": "PLUGSCRIBE_MACOS_BUILD_DEPS",
        "cache_name": "macos-runtime",
        "destination": "local-runtime-candidate",
    },
    "x86_64": {
        "manifest": "dependency_manifest_x86_64.json",
        "cache_env": "PLUGSCRIBE_MACOS_BUILD_DEPS_X86_64",
        "cache_name": "macos-runtime-x86_64",
        "destination": "local-runtime-candidate-x86_64",
    },
}


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def prepare(architecture: str) -> Path:
    settings = DEFAULTS[architecture]
    manifest = Path(__file__).with_name(settings["manifest"])
    destination = ROOT / "build" / "macos" / settings["destination"]
    work_root = Path(
        os.environ.get(
            "PLUGSCRIBE_WORK_ROOT",
            str(Path.home() / "plugscribe-work"),
        )
    ).expanduser()
    cache = Path(
        os.environ.get(
            settings["cache_env"],
            str(work_root / "cache" / "build-deps" / settings["cache_name"]),
        )
    ).expanduser().resolve()
    files = json.loads(manifest.read_text(encoding="utf-8"))["files"]
    if destination.exists():
        shutil.rmtree(destination)
    destination.mkdir(parents=True)
    for name, expected in files.items():
        source = cache / name
        if not source.is_file():
            raise SystemExit(f"missing cached macOS dependency: {source}")
        actual = sha256_file(source)
        if actual.lower() != str(expected).lower():
            raise SystemExit(f"SHA256 mismatch for cached macOS dependency: {name}")
        target = destination / name
        shutil.copy2(source, target)
        if name in {"ffmpeg", "ffprobe", "whisper-cli"}:
            target.chmod(0o755)
    subprocess.run(
        [str(Path(__file__).with_name("verify_local_runtime.sh")), str(destination), architecture],
        cwd=ROOT,
        check=True,
    )
    print(f"verified and staged {architecture} macOS build dependencies from {cache}")
    return destination


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--architecture", choices=("arm64", "x86_64"), default="arm64")
    args = parser.parse_args()
    prepare(args.architecture)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

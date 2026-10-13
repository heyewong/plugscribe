#!/usr/bin/env python3
"""Stage the pinned universal2 speaker runtime from an official archive."""
from __future__ import annotations

import argparse
import hashlib
import shutil
import tarfile
from pathlib import Path

ARCHIVE_SHA256 = "636b439c75031d892636dfdd2000a0233e4a30a08b030697e91f8aa389431b83"
ARCHIVE_URL = "https://github.com/k2-fsa/sherpa-onnx/releases/download/v1.13.8/sherpa-onnx-v1.13.8-osx-universal2-shared-no-tts.tar.bz2"
PREFIX = "sherpa-onnx-v1.13.8-osx-universal2-shared-no-tts"
FILES = ("bin/sherpa-onnx-offline-speaker-diarization", "lib/libonnxruntime.dylib", "lib/libsherpa-onnx-c-api.dylib")


def stage(archive_path: Path, runtime: Path) -> None:
    with archive_path.open("rb") as handle:
        if hashlib.file_digest(handle, "sha256").hexdigest() != ARCHIVE_SHA256:
            raise ValueError("sherpa-onnx runtime archive SHA256 mismatch")
    target = runtime / "diarization"
    with tarfile.open(archive_path) as archive:
        for name in FILES:
            member = archive.getmember(f"{PREFIX}/{name}")
            if not member.isfile():
                raise ValueError("runtime archive member is not a regular file")
            destination = target / name
            destination.parent.mkdir(parents=True, exist_ok=True)
            with archive.extractfile(member) as source, destination.open("wb") as output:
                shutil.copyfileobj(source, output)
            destination.chmod(0o755)
    shutil.copy2(Path(__file__).with_name("DIARIZATION_LICENSES.txt"), target / "LICENSES.txt")
    (target / "PROVENANCE.txt").write_text(f"sherpa-onnx 1.13.8 universal2 CPU runtime\n{ARCHIVE_URL}\nSHA256 {ARCHIVE_SHA256}\n", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--runtime", type=Path, required=True)
    args = parser.parse_args()
    stage(args.archive, args.runtime)

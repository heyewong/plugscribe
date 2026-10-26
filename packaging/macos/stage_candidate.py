#!/usr/bin/env python3
"""Audit each macOS release, verify its metadata, then stage the CI candidate.

This is the single owner of "did this build actually produce what the release
needs". It derives every path from ``release_self_use`` (the same functions the
builder used), re-runs the read-only release gate with ``--verify-dmg``, checks
that the manifest and checksum file agree with the bytes on disk, and only then
copies the payload into the artifact directory and writes the candidate report.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))

from release_self_use import APP_NAME, dmg_name, release_name  # noqa: E402

AUDIT_SCRIPT = HERE / "audit_release.py"
METADATA_FILES = ("SHA256SUMS.txt", "RELEASE_MANIFEST.json", "README.txt", "THIRD_PARTY_NOTICES.txt")
PLATFORM_KEYS = {"arm64": "darwin/arm64", "x86_64": "darwin/x86_64"}


class StageError(RuntimeError):
    """Raised when a built release does not match what publishing requires."""


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_release(version: str, architecture: str, release: Path) -> tuple[Path, str, int]:
    """Return the DMG path, digest and size for a release that passes every check."""
    if architecture not in PLATFORM_KEYS:
        raise StageError(f"unsupported architecture: {architecture}")
    dmg = release / dmg_name(version, architecture)
    if not dmg.is_file():
        raise StageError(f"missing DMG: {dmg}")
    if not (release / APP_NAME).is_dir():
        raise StageError(f"missing app bundle: {release / APP_NAME}")

    expected_digest = sha256_file(dmg)
    size = dmg.stat().st_size

    manifest_path = release / "RELEASE_MANIFEST.json"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise StageError(f"unreadable release manifest: {manifest_path} ({error})") from error
    artifacts = manifest.get("artifacts") or {}
    checks = {
        "version": (manifest.get("version"), version),
        "architecture": (manifest.get("architecture"), architecture),
        "dmg": (artifacts.get("dmg"), dmg.name),
        "dmg_sha256": (artifacts.get("dmg_sha256"), expected_digest),
        "dmg_bytes": (artifacts.get("dmg_bytes"), size),
    }
    for field, (actual, wanted) in checks.items():
        if actual != wanted:
            raise StageError(f"{dmg.name}: manifest {field} is {actual!r}, expected {wanted!r}")

    sums_path = release / "SHA256SUMS.txt"
    try:
        sums = sums_path.read_text(encoding="utf-8").splitlines()
    except OSError as error:
        raise StageError(f"unreadable checksum file: {sums_path} ({error})") from error
    recorded = [line.split() for line in sums if line and not line.startswith("#")]
    if not any(len(parts) == 2 and parts[0] == expected_digest and parts[1] == dmg.name for parts in recorded):
        raise StageError(f"{sums_path} does not record {dmg.name} with its actual SHA-256")
    return dmg, expected_digest, size


def stage(
    *,
    version: str,
    architectures: list[str],
    release_root: Path,
    artifact_dir: Path,
    pipeline: str,
    commit: str,
    event: str = "",
    tag: str = "",
    run: Callable[..., subprocess.CompletedProcess] | None = None,
) -> dict[str, Any]:
    """Verify every architecture, copy the artifacts, and return the report."""
    audit_command = run or subprocess.run
    records: list[dict[str, Any]] = []
    payload: list[tuple[str, Path, Path]] = []
    for architecture in architectures:
        release = release_root / release_name(version, architecture)
        dmg, digest, size = verify_release(version, architecture, release)

        audit = audit_command(
            [sys.executable, str(AUDIT_SCRIPT), str(release / APP_NAME),
             "--dmg", str(dmg), "--verify-dmg", "--architecture", architecture],
            cwd=ROOT,
            check=False,
        )
        if audit.returncode != 0:
            raise StageError(f"release gate failed for {architecture}")

        records.append({
            "name": dmg.name,
            "sha256": digest,
            "bytes": size,
            "platform": PLATFORM_KEYS[architecture],
        })
        payload.append((architecture, release, dmg))

    artifact_dir.mkdir(parents=True, exist_ok=True)
    for architecture, release, dmg in payload:
        shutil.copy2(dmg, artifact_dir / dmg.name)
        metadata_dir = artifact_dir / architecture
        metadata_dir.mkdir(parents=True, exist_ok=True)
        for name in METADATA_FILES:
            source = release / name
            if not source.is_file():
                raise StageError(f"missing release metadata: {source}")
            shutil.copy2(source, metadata_dir / name)

    report = {
        "artifacts": records,
        "artifact": records[0]["name"],
        "sha256": records[0]["sha256"],
        "bytes": records[0]["bytes"],
        "audit": "passed",
        "commit": commit,
        "pipeline": pipeline,
        "event": event,
        "tag": tag,
        "version": version,
    }
    (artifact_dir / "RELEASE-CANDIDATE.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--version", required=True)
    parser.add_argument("--architecture", action="append", required=True, choices=tuple(PLATFORM_KEYS))
    parser.add_argument("--release-root", type=Path, default=ROOT / "release")
    parser.add_argument("--artifact-dir", type=Path, required=True)
    parser.add_argument("--pipeline", required=True)
    parser.add_argument("--commit", required=True)
    parser.add_argument("--event", default="")
    parser.add_argument("--tag", default="")
    args = parser.parse_args(argv)
    try:
        stage(
            version=args.version,
            architectures=args.architecture,
            release_root=args.release_root,
            artifact_dir=args.artifact_dir,
            pipeline=args.pipeline,
            commit=args.commit,
            event=args.event,
            tag=args.tag,
        )
    except StageError as error:
        print(f"错误：{error}", file=sys.stderr)
        return 1
    print(f"macOS candidate staged at {args.artifact_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Build, merge and validate the PlugScribe update manifest.

The manifest is the feed desktop clients read to discover new versions. It is
host-independent by design: each release job emits a per-platform *fragment*
(the artifact it just built), and the fragments are merged into one manifest
that is published on a self-hosted download entry (0ma.ai / object storage).

The format is deliberately close to the Sparkle/WinSparkle appcast shape so a
later move to those frameworks does not change the data model:

- ``version`` is the human version; ``build`` is the monotonic integer clients
  compare (derived from the ``-beta.N`` suffix unless overridden);
- each entry carries an exact ``sha256`` and ``size`` for the payload;
- ``signature`` fields are reserved for the Ed25519 update signature and stay
  ``null`` until signing keys are provisioned.

Open-sourcing the repository is not required for any of this.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

SCHEMA = "plugscribe.update-manifest/1"
CHANNELS = frozenset({"beta", "stable"})
PLATFORMS: dict[str, frozenset[str]] = {
    "macos": frozenset({"arm64", "x86_64"}),
    "windows": frozenset({"x64"}),
}
DEFAULT_MIN_OS = {"macos": "13.0", "windows": "10"}
VERSION_RE = re.compile(r"^(?P<base>\d+\.\d+\.\d+)(?:-(?P<stage>[A-Za-z]+)\.(?P<num>\d+))?$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


class ManifestError(ValueError):
    """Raised when a manifest or its inputs are not publishable."""


def build_number(version: str) -> int:
    """Return the monotonic build number clients compare."""
    match = VERSION_RE.fullmatch(version)
    if not match:
        raise ManifestError(f"unsupported version: {version}")
    number = match.group("num")
    return int(number) if number is not None else 0


def channel_for(version: str) -> str:
    match = VERSION_RE.fullmatch(version)
    if not match:
        raise ManifestError(f"unsupported version: {version}")
    return "beta" if match.group("stage") else "stable"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


@dataclass(frozen=True)
class Artifact:
    platform: str
    arch: str
    file: Path
    min_os: str
    url_base: str
    signature: str | None = None

    def to_entry(self, *, require_file: bool = True) -> dict[str, Any]:
        allowed = PLATFORMS.get(self.platform)
        if allowed is None:
            raise ManifestError(f"unsupported platform: {self.platform}")
        if self.arch not in allowed:
            raise ManifestError(f"unsupported {self.platform} architecture: {self.arch}")
        if require_file and not self.file.is_file():
            raise ManifestError(f"artifact is missing: {self.file}")
        url = f"{self.url_base.rstrip('/')}/{self.file.name}"
        if not url.startswith("https://"):
            raise ManifestError(f"artifact url must use https: {url}")
        return {
            "platform": self.platform,
            "arch": self.arch,
            "min_os": self.min_os,
            "url": url,
            "size": self.file.stat().st_size,
            "sha256": sha256_file(self.file),
            "signature": self.signature,
        }


def parse_artifact_spec(spec: str, *, url_base: str, signature: str | None = None) -> Artifact:
    fields: dict[str, str] = {}
    for chunk in spec.split(","):
        if not chunk.strip():
            continue
        key, separator, value = chunk.partition("=")
        if not separator or not value:
            raise ManifestError(f"malformed artifact spec entry: {chunk!r}")
        fields[key.strip()] = value.strip()
    missing = {"platform", "arch", "file"} - fields.keys()
    if missing:
        raise ManifestError(f"artifact spec missing keys: {sorted(missing)}")
    platform = fields["platform"]
    return Artifact(
        platform=platform,
        arch=fields["arch"],
        file=Path(fields["file"]),
        min_os=fields.get("min_os", DEFAULT_MIN_OS.get(platform, "0")),
        url_base=url_base,
        signature=signature,
    )


def render(
    *,
    version: str,
    artifacts: Iterable[Artifact],
    url_base: str,
    channel: str | None = None,
    published_at: str | None = None,
    notes: str | None = None,
    build: int | None = None,
) -> dict[str, Any]:
    entries = [artifact.to_entry() for artifact in artifacts]
    manifest = {
        "schema": SCHEMA,
        "channel": channel or channel_for(version),
        "version": version,
        "build": build_number(version) if build is None else int(build),
        "published_at": published_at or datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "notes": notes,
        "entries": entries,
        "signature": None,
    }
    validate(manifest)
    return manifest


def validate(manifest: Any) -> None:
    if not isinstance(manifest, dict):
        raise ManifestError("manifest must be a JSON object")
    if manifest.get("schema") != SCHEMA:
        raise ManifestError(f"unexpected schema: {manifest.get('schema')!r}")
    channel = manifest.get("channel")
    if channel not in CHANNELS:
        raise ManifestError(f"unexpected channel: {channel!r}")
    version = manifest.get("version")
    if not isinstance(version, str) or not VERSION_RE.fullmatch(version):
        raise ManifestError(f"unexpected version: {version!r}")
    build = manifest.get("build")
    if not isinstance(build, int) or isinstance(build, bool) or build < 0:
        raise ManifestError(f"unexpected build: {build!r}")
    if not isinstance(manifest.get("published_at"), str) or not manifest["published_at"]:
        raise ManifestError("published_at is required")
    entries = manifest.get("entries")
    if not isinstance(entries, list) or not entries:
        raise ManifestError("manifest needs at least one entry")
    seen: set[tuple[str, str]] = set()
    for entry in entries:
        if not isinstance(entry, dict):
            raise ManifestError("entry must be a JSON object")
        platform = entry.get("platform")
        if platform not in PLATFORMS:
            raise ManifestError(f"unsupported platform: {platform!r}")
        arch = entry.get("arch")
        if arch not in PLATFORMS[platform]:
            raise ManifestError(f"unsupported {platform} architecture: {arch!r}")
        if not isinstance(entry.get("min_os"), str) or not entry["min_os"]:
            raise ManifestError("min_os is required")
        url = entry.get("url")
        if not isinstance(url, str) or not url.startswith("https://"):
            raise ManifestError(f"entry url must use https: {url!r}")
        size = entry.get("size")
        if not isinstance(size, int) or isinstance(size, bool) or size <= 0:
            raise ManifestError(f"entry size must be a positive integer: {size!r}")
        digest = entry.get("sha256")
        if not isinstance(digest, str) or not SHA256_RE.fullmatch(digest):
            raise ManifestError(f"entry sha256 must be 64 lowercase hex characters: {digest!r}")
        if entry.get("signature") is not None and not isinstance(entry["signature"], str):
            raise ManifestError("entry signature must be a string or null")
        key = (platform, arch)
        if key in seen:
            raise ManifestError(f"duplicate entry for {platform}/{arch}")
        seen.add(key)


def merge(manifests: Iterable[dict[str, Any]]) -> dict[str, Any]:
    collected = list(manifests)
    if not collected:
        raise ManifestError("nothing to merge")
    for manifest in collected:
        validate(manifest)
    version = collected[0]["version"]
    channel = collected[0]["channel"]
    for manifest in collected[1:]:
        if manifest["version"] != version or manifest["channel"] != channel:
            raise ManifestError("cannot merge manifests for different versions or channels")
    entries: dict[tuple[str, str], dict[str, Any]] = {}
    notes = None
    for manifest in collected:
        notes = notes or manifest.get("notes")
        for entry in manifest["entries"]:
            key = (entry["platform"], entry["arch"])
            existing = entries.get(key)
            if existing is not None and existing["sha256"] != entry["sha256"]:
                raise ManifestError(f"conflicting sha256 for {key[0]}/{key[1]}")
            entries[key] = entry
    merged = {
        "schema": SCHEMA,
        "channel": channel,
        "version": version,
        "build": collected[0]["build"],
        "published_at": min(manifest["published_at"] for manifest in collected),
        "notes": notes,
        "entries": [entries[key] for key in sorted(entries)],
        "signature": None,
    }
    validate(merged)
    return merged


def _load(path: Path) -> dict[str, Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ManifestError(f"cannot read manifest {path}: {error}") from error


def _write(path: Path, manifest: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    render_parser = commands.add_parser("render", help="emit one platform's manifest fragment")
    render_parser.add_argument("--version", required=True)
    render_parser.add_argument("--channel", choices=sorted(CHANNELS))
    render_parser.add_argument("--build", type=int)
    render_parser.add_argument("--base-url", required=True, help="self-hosted download base url for this release")
    render_parser.add_argument("--published-at")
    render_parser.add_argument("--notes")
    render_parser.add_argument("--artifact", action="append", required=True,
                               help="platform=macos,arch=arm64,file=/path,min_os=13.0")
    render_parser.add_argument("--output", type=Path, required=True)

    merge_parser = commands.add_parser("merge", help="merge fragments into one manifest")
    merge_parser.add_argument("--input", type=Path, action="append", required=True)
    merge_parser.add_argument("--output", type=Path, required=True)

    validate_parser = commands.add_parser("validate", help="validate a manifest file")
    validate_parser.add_argument("path", type=Path)

    args = parser.parse_args(argv)
    try:
        if args.command == "render":
            artifacts = [parse_artifact_spec(spec, url_base=args.base_url) for spec in args.artifact]
            manifest = render(
                version=args.version,
                artifacts=artifacts,
                url_base=args.base_url,
                channel=args.channel,
                build=args.build,
                published_at=args.published_at,
                notes=args.notes,
            )
            _write(args.output, manifest)
            print(f"wrote update manifest fragment for {args.version} ({len(manifest['entries'])} entries) to {args.output}")
        elif args.command == "merge":
            manifest = merge(_load(path) for path in args.input)
            _write(args.output, manifest)
            print(f"wrote merged update manifest for {manifest['version']} ({len(manifest['entries'])} entries) to {args.output}")
        else:
            validate(_load(args.path))
            print(f"valid update manifest: {args.path}")
    except ManifestError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

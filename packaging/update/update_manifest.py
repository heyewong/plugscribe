#!/usr/bin/env python3
"""Build and validate a PlugScribe stable/beta release manifest.

The manifest is the machine-readable feed the self-hosted download entry serves
at ``https://release.0ma.ai/meta/plugscribe/<channel>/desktop/latest.json``
(and the immutable
``/meta/plugscribe/<channel>/desktop/v<release>/release.json``). The legacy
``/plugscribe/<channel>/...`` routes remain available through the edge adapter.
The public contract lives in the ``0ma-release`` control-plane repo
(``docs/contracts/plugscribe-beta-manifest.md``,
``scripts/validate_plugscribe_manifest.py``); this module reproduces those rules
so a release fails locally instead of at publish time.

Contract (installer-only):

- exactly the fields ``schema``, ``product``, ``channel``, ``release``,
  ``published_at``, ``desktop``;
- ``schema=1``, ``product="plugscribe"``, ``channel`` matching the path;
- ``release`` without a ``v`` prefix; stable is ``X.Y.Z``, every other channel
  is ``X.Y.Z-<channel>.N`` (e.g. ``1.1.0-beta.6``);
- ``published_at`` in ``YYYY-MM-DDTHH:MM:SSZ`` (UTC, seconds, no offset);
- ``desktop`` maps ``darwin-arm64`` / ``darwin-x86_64`` (``.dmg``) and
  ``windows-x64`` (``.exe``) to ``{filename, url, size, sha256}``;
- each new ``url`` is the content-addressed
  ``https://release.0ma.ai/artifacts/plugscribe/desktop/<platform>/v<release>/<sha256>/<filename>``;
  legacy manifests using
  ``https://release.0ma.ai/dl/plugscribe/<channel>/v<release>/<sha256>/<filename>``
  remain valid, and a legacy URL without the digest segment is only accepted
  for payloads under 300 MB (larger installers must be content-addressed).

Channels publish no source archive. All three desktop platforms are bound to
the same release, so the manifest is assembled once the release carries every
installer; the ``0ma-release`` publisher then verifies the bytes and promotes.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCHEMA = 1
PRODUCT = "plugscribe"
DEFAULT_CHANNEL = "beta"
CHANNEL_RE = re.compile(r"^[a-z][a-z0-9-]{0,15}$")
PUBLIC_BASE = "https://release.0ma.ai"
FIELDS = {"schema", "product", "channel", "release", "published_at", "desktop"}
PLATFORM_SUFFIX = {"darwin-arm64": ".dmg", "darwin-x86_64": ".dmg", "windows-x64": ".exe"}
CONTENT_ADDRESSED_MIN_BYTES = 300_000_000
PUBLISHED_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
DIGEST_RE = re.compile(r"^[0-9a-f]{64}$")


class ManifestError(ValueError):
    """Raised when a manifest or its inputs are not publishable."""


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def release_re(channel: str) -> re.Pattern[str]:
    core = r"\d+\.\d+\.\d+"
    if channel == "stable":
        return re.compile(rf"^{core}$")
    return re.compile(rf"^{core}-{re.escape(channel)}\.\d+$")


def content_addressed_url(platform: str, release: str, digest: str, filename: str) -> str:
    return f"{PUBLIC_BASE}/artifacts/plugscribe/desktop/{platform}/v{release}/{digest}/{filename}"


def legacy_content_addressed_url(channel: str, release: str, digest: str, filename: str) -> str:
    return f"{PUBLIC_BASE}/dl/plugscribe/{channel}/v{release}/{digest}/{filename}"


def legacy_url(channel: str, release: str, filename: str) -> str:
    return f"{PUBLIC_BASE}/dl/plugscribe/{channel}/v{release}/{filename}"


def published_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def build_manifest(
    *,
    release: str,
    desktop: dict[str, Path],
    published_at: str | None = None,
    channel: str = DEFAULT_CHANNEL,
) -> dict[str, Any]:
    if not CHANNEL_RE.fullmatch(channel):
        raise ManifestError(f"invalid PlugScribe channel: {channel!r}")
    entries: dict[str, Any] = {}
    for platform, path in desktop.items():
        digest = sha256_file(path)
        entries[platform] = {
            "filename": path.name,
            "url": content_addressed_url(platform, release, digest, path.name),
            "size": path.stat().st_size,
            "sha256": digest,
        }
    manifest = {
        "schema": SCHEMA,
        "product": PRODUCT,
        "channel": channel,
        "release": release,
        "published_at": published_at or published_now(),
        "desktop": entries,
    }
    validate(manifest, channel=channel)
    return manifest


def _allowed_urls(
    channel: str,
    release: str,
    platform: str,
    filename: str,
    digest: str,
    size: int,
) -> set[str]:
    allowed = {
        content_addressed_url(platform, release, digest, filename),
        legacy_content_addressed_url(channel, release, digest, filename),
    }
    if size <= CONTENT_ADDRESSED_MIN_BYTES:
        allowed.add(legacy_url(channel, release, filename))
    return allowed


def validate(manifest: Any, *, channel: str = DEFAULT_CHANNEL) -> None:
    if not CHANNEL_RE.fullmatch(channel):
        raise ManifestError(f"invalid PlugScribe channel: {channel!r}")
    if not isinstance(manifest, dict) or set(manifest) != FIELDS:
        raise ManifestError("PlugScribe fields differ from the installer-only contract")
    if (manifest["schema"], manifest["product"], manifest["channel"]) != (SCHEMA, PRODUCT, channel):
        raise ManifestError(f"wrong PlugScribe {channel} identity")
    release = manifest["release"]
    if not isinstance(release, str) or not release_re(channel).fullmatch(release):
        raise ManifestError(f"invalid PlugScribe {channel} release")
    published = manifest["published_at"]
    if not isinstance(published, str) or not PUBLISHED_RE.fullmatch(published):
        raise ManifestError(f"invalid PlugScribe {channel} date (expected YYYY-MM-DDTHH:MM:SSZ)")
    desktop = manifest["desktop"]
    if not isinstance(desktop, dict) or not desktop or set(desktop) - set(PLATFORM_SUFFIX):
        raise ManifestError(f"invalid PlugScribe {channel} platforms")
    for platform, artifact in desktop.items():
        if not isinstance(artifact, dict) or set(artifact) != {"filename", "url", "size", "sha256"}:
            raise ManifestError(f"invalid {platform} artifact fields")
        filename = artifact["filename"]
        suffix = PLATFORM_SUFFIX[platform]
        if not isinstance(filename, str) or not re.fullmatch(rf"[A-Za-z0-9._-]+{re.escape(suffix)}", filename):
            raise ManifestError(f"invalid {platform} installer filename")
        size = artifact["size"]
        if not isinstance(size, int) or isinstance(size, bool) or size <= 0:
            raise ManifestError(f"invalid {platform} installer size")
        digest = artifact["sha256"]
        if not isinstance(digest, str) or not DIGEST_RE.fullmatch(digest):
            raise ManifestError(f"invalid {platform} installer digest")
        if artifact["url"] not in _allowed_urls(channel, release, platform, filename, digest, size):
            raise ManifestError(f"invalid {platform} installer URL")


def parse_desktop_spec(spec: str) -> tuple[str, Path]:
    platform, separator, raw = spec.partition("=")
    platform = platform.strip()
    if not separator or not raw.strip():
        raise ManifestError(f"malformed desktop spec: {spec!r}")
    if platform not in PLATFORM_SUFFIX:
        raise ManifestError(f"unsupported platform: {platform}")
    path = Path(raw.strip())
    if not path.is_file():
        raise ManifestError(f"installer is missing: {path}")
    return platform, path


def _write(path: Path, manifest: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    render = commands.add_parser("render", help="emit a PlugScribe release manifest")
    render.add_argument("--release", required=True, help="e.g. 0.1.0-beta.6 (no v prefix)")
    render.add_argument("--channel", default=DEFAULT_CHANNEL, help="stable, beta, or a future channel name")
    render.add_argument("--desktop", action="append", required=True,
                        help="darwin-arm64=/path/PlugScribe-<version>-macos-arm64.dmg")
    render.add_argument("--published-at", help="YYYY-MM-DDTHH:MM:SSZ (defaults to now UTC)")
    render.add_argument("--output", type=Path, required=True)

    validate_parser = commands.add_parser("validate", help="validate a manifest file")
    validate_parser.add_argument("path", type=Path)
    validate_parser.add_argument("--channel", default=DEFAULT_CHANNEL)

    args = parser.parse_args(argv)
    try:
        if args.command == "render":
            desktop: dict[str, Path] = {}
            for spec in args.desktop:
                platform, path = parse_desktop_spec(spec)
                if platform in desktop:
                    raise ManifestError(f"duplicate desktop platform: {platform}")
                desktop[platform] = path
            manifest = build_manifest(
                release=args.release,
                desktop=desktop,
                published_at=args.published_at,
                channel=args.channel,
            )
            _write(args.output, manifest)
            print(f"wrote PlugScribe {args.channel} manifest {args.release} ({len(manifest['desktop'])} desktop entries) to {args.output}")
        else:
            try:
                value = json.loads(args.path.read_bytes())
            except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
                raise ManifestError(f"cannot read manifest {args.path}: {error}") from error
            validate(value, channel=args.channel)
            print(f"valid PlugScribe {args.channel} manifest: {args.path}")
    except ManifestError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

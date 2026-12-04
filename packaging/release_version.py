#!/usr/bin/env python3
"""Resolve the release version every packaging lane uses.

Resolution order, first match wins:

1. ``--version`` or ``PLUGSCRIBE_VERSION`` — an explicit request.
2. ``CI_COMMIT_TAG`` — a tag pipeline is authoritative for its own build.
3. the newest reachable ``vX.Y.Z`` tag — push builds are labelled with the
   latest released version, never with a version written into a script.

There is deliberately no hardcoded fallback. A checkout with no reachable
version tag fails instead of silently labelling a build as some release it is
not; locally that means ``git fetch --tags`` before building a candidate.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from functools import cmp_to_key
from pathlib import Path
from typing import Callable

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from plugscribe import versioning  # noqa: E402

TAG_GLOB = "v[0-9]*"


class VersionError(RuntimeError):
    """Raised when no usable release version can be determined."""


def normalize(value: str) -> str:
    """Return ``value`` without a leading ``v``, or raise when it is unusable."""
    candidate = versioning.normalize(str(value))
    if candidate is None:
        raise VersionError(f"unsupported release version: {value!r}")
    return candidate


def newest_tag(run: Callable[..., subprocess.CompletedProcess] | None = None) -> str | None:
    """The highest SemVer tag, or None when git cannot answer."""
    result = (run or subprocess.run)(
        ["git", "tag", "--list", TAG_GLOB],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        return None
    tags = [line.strip() for line in result.stdout.splitlines() if line.strip()]
    versions = [tag for tag in tags if versioning.parse(tag) is not None]
    if not versions:
        return None
    return max(versions, key=cmp_to_key(versioning.compare))


def resolve(
    explicit: str | None = None,
    tag: str | None = None,
    tag_lookup: Callable[[], str | None] = newest_tag,
) -> str:
    """Return the single release version this build must carry."""
    for value in (explicit, tag):
        if value and str(value).strip():
            return normalize(value)
    found = tag_lookup()
    if not found:
        raise VersionError(
            "no release version: pass --version, set CI_COMMIT_TAG, "
            "or fetch a vMAJOR.MINOR.PATCH tag"
        )
    return normalize(found)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--version", help="explicit SemVer version, e.g. 0.1.0-beta.12")
    args = parser.parse_args(argv)
    try:
        version = resolve(args.version or os.environ.get("PLUGSCRIBE_VERSION"),
                          os.environ.get("CI_COMMIT_TAG"))
    except VersionError as error:
        print(f"错误：{error}", file=sys.stderr)
        return 1
    print(version)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

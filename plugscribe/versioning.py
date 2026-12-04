"""Semantic Versioning 2.0 parsing and precedence rules."""

from __future__ import annotations

import re
from dataclasses import dataclass


SEMVER_RE = re.compile(
    r"^(?P<major>0|[1-9]\d*)\.(?P<minor>0|[1-9]\d*)\.(?P<patch>0|[1-9]\d*)"
    r"(?:-(?P<prerelease>(?:0|[1-9]\d*|\d*[A-Za-z-][0-9A-Za-z-]*)"
    r"(?:\.(?:0|[1-9]\d*|\d*[A-Za-z-][0-9A-Za-z-]*))*))?"
    r"(?:\+(?P<build>[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?$"
)


@dataclass(frozen=True)
class Version:
    major: int
    minor: int
    patch: int
    prerelease: tuple[str, ...] = ()
    build: tuple[str, ...] = ()

    @property
    def core(self) -> str:
        return f"{self.major}.{self.minor}.{self.patch}"

    def __str__(self) -> str:
        value = self.core
        if self.prerelease:
            value += "-" + ".".join(self.prerelease)
        if self.build:
            value += "+" + ".".join(self.build)
        return value


def parse(value: str) -> Version | None:
    """Parse a SemVer string; a leading ``v`` tag prefix is accepted."""
    candidate = str(value).strip()
    if candidate.startswith("v"):
        candidate = candidate[1:]
    match = SEMVER_RE.fullmatch(candidate)
    if not match:
        return None
    prerelease = tuple(filter(None, (match.group("prerelease") or "").split(".")))
    build = tuple(filter(None, (match.group("build") or "").split(".")))
    return Version(
        major=int(match.group("major")),
        minor=int(match.group("minor")),
        patch=int(match.group("patch")),
        prerelease=prerelease,
        build=build,
    )


def normalize(value: str) -> str | None:
    parsed = parse(value)
    return str(parsed) if parsed else None


def _compare_prerelease(left: tuple[str, ...], right: tuple[str, ...]) -> int:
    if not left and not right:
        return 0
    if not left:
        return 1
    if not right:
        return -1
    for left_id, right_id in zip(left, right):
        if left_id == right_id:
            continue
        left_numeric = left_id.isdigit()
        right_numeric = right_id.isdigit()
        if left_numeric and right_numeric:
            left_number, right_number = int(left_id), int(right_id)
            return 1 if left_number > right_number else -1
        if left_numeric != right_numeric:
            return -1 if left_numeric else 1
        return 1 if left_id > right_id else -1
    if len(left) == len(right):
        return 0
    return 1 if len(left) > len(right) else -1


def compare(left: Version | str, right: Version | str) -> int | None:
    """Compare semantic precedence; build metadata is ignored."""
    left_version = parse(left) if isinstance(left, str) else left
    right_version = parse(right) if isinstance(right, str) else right
    if left_version is None or right_version is None:
        return None
    left_core = (left_version.major, left_version.minor, left_version.patch)
    right_core = (right_version.major, right_version.minor, right_version.patch)
    if left_core != right_core:
        return 1 if left_core > right_core else -1
    return _compare_prerelease(left_version.prerelease, right_version.prerelease)


def is_valid(value: str) -> bool:
    return parse(value) is not None

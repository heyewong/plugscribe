"""Update channels ordered from most stable to least stable.

Clients on a channel consider every channel above it in this list, so a beta
client can promote itself to a newer stable release without a separate build.
Adding a future channel means adding its name here and publishing a matching
manifest path; update selection stays SemVer-driven.
"""

from __future__ import annotations

from . import versioning

CHANNEL_ORDER = ("stable", "beta", "alpha", "dev")
DEFAULT_CHANNEL = "stable"


class ChannelError(ValueError):
    pass


def validate(value: str) -> str:
    candidate = str(value).strip().lower()
    if candidate not in CHANNEL_ORDER:
        raise ChannelError(f"不支持的更新通道：{value}")
    return candidate


def infer(version: str) -> str:
    """Infer a channel from an installed version when config has none."""
    parsed = versioning.parse(version)
    if parsed is None:
        return "beta"
    if not parsed.prerelease:
        return "stable"
    name = parsed.prerelease[0]
    return name if name in CHANNEL_ORDER else "beta"


def candidates(channel: str) -> tuple[str, ...]:
    """Channels this client may install, from most to least stable."""
    current = validate(channel)
    return CHANNEL_ORDER[: CHANNEL_ORDER.index(current) + 1]

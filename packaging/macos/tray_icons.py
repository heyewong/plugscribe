#!/usr/bin/env python3
"""Menu bar state icon inventory shared by the macOS builder and release gate.

The brand library ships one template PNG per state and per scale.  The shell
can only reach a subset of these states today; the remaining states are part
of the same delivered set and travel with the bundle so the menu bar keeps a
single source of artwork.
"""

from __future__ import annotations


# States the macOS shell can reach today.
SHELL_STATES = (
    "idle",
    "starting",
    "processing",
    "disconnected",
    "stopped",
    "restarting",
    "quitting",
    "startup_failed",
    "gave_up",
)

# Delivered states that are not wired to a runtime signal yet.
RESERVED_STATES = (
    "importing",
    "transcribing",
    "exporting",
    "completed",
    "failed",
    "warning",
    "safe_to_disconnect",
    "recording",
    "paused",
    "listening",
    "forwarding",
)

TRAY_STATES = SHELL_STATES + RESERVED_STATES

# 18pt menu bar icons: 18px for 1x displays, 36px for 2x (Retina).
TRAY_ICON_SIZES = (18, 36)

"""Safe discovery of removable Windows recorder volumes."""
from __future__ import annotations

import ctypes
from itertools import islice
from pathlib import Path
from typing import Any

DRIVE_REMOVABLE = 2
AUDIO_EXTENSIONS = frozenset({".wav", ".mp3", ".m4a"})
COMMON_DIRECTORIES = ("PRIVATE/SONY/REC_FILE", "REC_FILE", "RECORD", "RECORDINGS", "VOICE")


class WinVolumeAPI:
    def GetLogicalDrives(self) -> int:
        return int(ctypes.windll.kernel32.GetLogicalDrives())

    def GetDriveTypeW(self, path: str) -> int:
        return int(ctypes.windll.kernel32.GetDriveTypeW(path))

    def GetVolumeInformationW(self, path: str) -> int | None:
        """Return the volume serial number, or None when it cannot be read."""
        serial = ctypes.c_ulong()
        ok = ctypes.windll.kernel32.GetVolumeInformationW(
            str(path), None, 0, ctypes.byref(serial), None, None, None, 0
        )
        return int(serial.value) if ok else None


def _contains_audio(path: Path) -> bool:
    if not path.is_dir():
        return False
    try:
        entries = list(islice(path.iterdir(), 2048))
        if any(item.is_file() and item.suffix.lower() in AUDIO_EXTENSIONS for item in entries):
            return True
        # Recorder layouts commonly put files one or two levels below the
        # named directory; keep this bounded rather than recursively walking
        # an entire removable volume.
        for child in entries:
            if child.is_dir():
                nested = list(islice(child.iterdir(), 2048))
                if any(item.is_file() and item.suffix.lower() in AUDIO_EXTENSIONS for item in nested):
                    return True
        return False
    except OSError:
        return False


def candidate_audio_directories(volume: Path) -> tuple[Path, ...]:
    """Return recorder directories on *volume*, capability-marked first."""
    volume = Path(volume)
    candidates: list[Path] = []
    # A capability file identifies the recorder layout; search shallowly and
    # only beneath the volume (never a fixed/system drive).
    # Known recorder directories are intentionally checked directly.  A
    # capability marker is metadata, not a recording directory, and must not
    # trigger an unbounded walk of the volume.
    known = [volume / name for name in COMMON_DIRECTORIES]
    candidates.extend(known)
    # Preserve order while handling case-insensitive duplicate paths.
    seen: set[str] = set()
    result = []
    for path in candidates:
        key = str(path).casefold()
        if key not in seen and _contains_audio(path):
            seen.add(key)
            result.append(path)
    return tuple(result)


def removable_drive_roots(*, api: Any | None = None, platform: str | None = None) -> tuple[Path, ...]:
    """Discover audio roots on removable Windows drives only."""
    if platform is not None and not platform.lower().startswith("win"):
        return ()
    api = api or WinVolumeAPI()
    mask = int(api.GetLogicalDrives())
    volumes: list[Path] = []
    for index in range(26):
        if mask & (1 << index):
            drive = f"{chr(65 + index)}:/"
            if int(api.GetDriveTypeW(drive)) == DRIVE_REMOVABLE:
                volumes.append(Path(drive))
    roots: list[Path] = []
    seen: set[str] = set()
    for volume in volumes:
        for root in candidate_audio_directories(volume):
            key = str(root).casefold()
            if key not in seen:
                seen.add(key)
                roots.append(root)
    return tuple(roots)

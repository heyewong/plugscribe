import tempfile
import unittest
from types import SimpleNamespace
from pathlib import Path
from unittest.mock import patch

from plugscribe.windows_volumes import DRIVE_REMOVABLE, candidate_audio_directories, removable_drive_roots
from plugscribe.pipeline import Pipeline


class FakeAPI:
    def __init__(self, drives):
        self.drives = drives

    def GetLogicalDrives(self):
        return sum(1 << (ord(key) - 65) for key in self.drives)

    def GetDriveTypeW(self, path):
        return self.drives.get(path[0], 3)


class WindowsVolumeDiscoveryTests(unittest.TestCase):
    def test_two_removable_volumes_and_fixed_drive_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            # A colon is a drive separator on Windows and cannot be used in a
            # temporary directory component.  The patched Path constructor
            # maps the API's A:/ and B:/ probes to portable fixture folders.
            a, b = Path(tmp) / "drive-a", Path(tmp) / "drive-b"
            (a / "RECORD").mkdir(parents=True); (a / "RECORD" / "x.WAV").touch()
            (b / "VOICE").mkdir(parents=True); (b / "VOICE" / "y.mp3").touch()
            mapping = {"A": DRIVE_REMOVABLE, "B": DRIVE_REMOVABLE, "C": 3}
            with patch("plugscribe.windows_volumes.Path", side_effect=lambda s: a if s == "A:/" else b if s == "B:/" else Path(s)):
                roots = removable_drive_roots(api=FakeAPI(mapping), platform="win32")
            self.assertEqual(len(roots), 2)

    def test_no_audio_and_nested_audio(self):
        with tempfile.TemporaryDirectory() as tmp:
            volume = Path(tmp)
            (volume / "RECORD").mkdir()
            self.assertEqual(candidate_audio_directories(volume), ())
            (volume / "RECORD" / "day").mkdir()
            (volume / "RECORD" / "day" / "nested.m4a").touch()
            self.assertEqual(candidate_audio_directories(volume), (volume / "RECORD",))

    def test_capability_marker_does_not_return_marker_parent(self):
        with tempfile.TemporaryDirectory() as tmp:
            volume = Path(tmp)
            (volume / "PRIVATE" / "SONY").mkdir(parents=True)
            (volume / "PRIVATE" / "SONY" / "capability_02.xml").touch()
            self.assertEqual(candidate_audio_directories(volume), ())

    def test_non_windows_is_empty(self):
        self.assertEqual(removable_drive_roots(api=FakeAPI({}), platform="darwin"), ())

    def test_pipeline_dynamic_roots_case_insensitive_deduplication(self):
        pipeline = Pipeline.__new__(Pipeline)
        pipeline.config = SimpleNamespace(source_dirs=(Path("/tmp/Recorder"), Path("/tmp/recorder")))
        with patch("plugscribe.pipeline.platform_support.is_windows", return_value=True), \
             patch("plugscribe.pipeline.removable_drive_roots", return_value=(Path("/tmp/RECORDER"), Path("/tmp/Other"))):
            self.assertEqual(pipeline.scan_roots(), (Path("/tmp/Recorder"), Path("/tmp/Other")))

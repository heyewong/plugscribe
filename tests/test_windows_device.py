import os
import tempfile
import unittest
from pathlib import Path, PureWindowsPath

from plugscribe.device import _read_capability, volume_name, volume_root_for


class WindowsDeviceIdentityTests(unittest.TestCase):
    def test_deep_rec_file_resolves_to_drive_root(self):
        source = PureWindowsPath(r"E:\PRIVATE\SONY\REC_FILE")
        self.assertEqual(volume_root_for(source, platform="win32"), PureWindowsPath("E:/"))

    def test_drive_roots_have_distinct_stable_paths(self):
        a = volume_root_for(PureWindowsPath(r"E:\PRIVATE\SONY\REC_FILE"), platform="win32")
        b = volume_root_for(PureWindowsPath(r"F:\PRIVATE\SONY\REC_FILE"), platform="win32")
        self.assertNotEqual(a, b)

    def test_volume_name_uses_injected_resolver(self):
        source = PureWindowsPath(r"E:\PRIVATE\SONY\REC_FILE")
        self.assertEqual(volume_name(source, platform="win32", resolver=lambda root: "PX470"), "PX470")

    @unittest.skipUnless(os.name != "nt", "macOS volume paths are not Windows semantics")
    def test_macos_volume_and_capability_xml(self):
        with tempfile.TemporaryDirectory() as temp:
            capability = Path(temp) / "capability_02.xml"
            capability.write_text(
                "<Capability><Model>PX470</Model><Manufacturer>Sony</Manufacturer></Capability>",
                encoding="utf-8",
            )
            self.assertEqual(volume_root_for(Path("/Volumes/SONY/PRIVATE/SONY/REC_FILE")), Path("/Volumes/SONY"))
            self.assertEqual(_read_capability(capability), ("PX470", "Sony"))


if __name__ == "__main__":
    unittest.main()

import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from pathlib import Path, PureWindowsPath

from plugscribe.device import _read_capability, _windows_disk_model, device_info, volume_name, volume_root_for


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


    def test_windows_missing_capability_uses_usb_disk_model(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "DAT"
            source.mkdir()
            with patch("plugscribe.device.volume_root_for", return_value=root), \
                 patch("plugscribe.device.volume_name", return_value="DAT"), \
                 patch("plugscribe.device._windows_disk_model", return_value="SONY IC RECORDER USB Device"):
                info = device_info(source, platform="win32")
            self.assertEqual(info["model"], "SONY IC RECORDER USB Device")
            self.assertEqual(info["volume"], "DAT")

    def test_windows_nested_sony_capability_supplies_model(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "REC_FILE"
            source.mkdir()
            capability = root / "PRIVATE" / "SONY" / "capability_02.xml"
            capability.parent.mkdir(parents=True)
            capability.write_text(
                "<Capability><Model>PX470</Model><Manufacturer>Sony</Manufacturer></Capability>",
                encoding="utf-8",
            )
            with patch("plugscribe.device.volume_root_for", return_value=root), \
                 patch("plugscribe.device.volume_name", return_value="IC RECORDER"), \
                 patch("plugscribe.device._windows_disk_model") as disk_model:
                info = device_info(source, platform="win32")
            disk_model.assert_not_called()
            self.assertEqual(info["model"], "PX470")
            self.assertEqual(info["manufacturer"], "Sony")

    def test_windows_disk_model_parses_cim_response(self):
        response = SimpleNamespace(returncode=0, stdout='{"model":"SONY IC RECORDER USB Device"}')
        with patch("plugscribe.device.subprocess.run", return_value=response):
            self.assertEqual(_windows_disk_model(PureWindowsPath("F:/")), "SONY IC RECORDER USB Device")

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

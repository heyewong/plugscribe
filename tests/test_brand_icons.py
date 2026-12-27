from __future__ import annotations

import importlib.util
import json
import re
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
import zlib
from pathlib import Path


ROOT = Path(__file__).parents[1]
BRAND = ROOT / "assets"

PACKAGING_MACOS = str(ROOT / "packaging/macos")
if PACKAGING_MACOS not in sys.path:
    sys.path.insert(0, PACKAGING_MACOS)

from tray_icons import SHELL_STATES, TRAY_ICON_SIZES, TRAY_STATES  # noqa: E402

BUILD_SPEC = importlib.util.spec_from_file_location("plugscribe_macos_builder", ROOT / "packaging/macos/build_app.py")
assert BUILD_SPEC and BUILD_SPEC.loader
BUILD_APP = importlib.util.module_from_spec(BUILD_SPEC)
BUILD_SPEC.loader.exec_module(BUILD_APP)

AUDIT_SPEC = importlib.util.spec_from_file_location("plugscribe_macos_audit", ROOT / "packaging/macos/audit_release.py")
assert AUDIT_SPEC and AUDIT_SPEC.loader
AUDIT = importlib.util.module_from_spec(AUDIT_SPEC)
AUDIT_SPEC.loader.exec_module(AUDIT)


def read_png(path: Path) -> tuple[int, int, list[tuple[int, int, int, int]]]:
    """Decode a non-interlaced 8 bit PNG into RGBA pixels.

    The tray artwork ships as plain RGBA files, so a small decoder keeps the
    check runnable on every platform the unit tests use.
    """
    data = path.read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n", f"{path} is not a PNG"
    position = 8
    width = height = color_type = bit_depth = interlace = 0
    compressed = b""
    while position < len(data):
        length = struct.unpack(">I", data[position:position + 4])[0]
        kind = data[position + 4:position + 8]
        chunk = data[position + 8:position + 8 + length]
        position += 12 + length
        if kind == b"IHDR":
            width, height, bit_depth, color_type, _, _, interlace = struct.unpack(">IIBBBBB", chunk[:13])
        elif kind == b"IDAT":
            compressed += chunk
        elif kind == b"IEND":
            break
    assert bit_depth == 8 and interlace == 0, f"{path} must be a non-interlaced 8 bit PNG"
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[color_type]
    raw = zlib.decompress(compressed)
    stride = width * channels
    previous = bytearray(stride)
    pixels: list[tuple[int, int, int, int]] = []
    offset = 0
    for _ in range(height):
        filter_type = raw[offset]
        offset += 1
        line = bytearray(raw[offset:offset + stride])
        offset += stride
        for index in range(stride):
            left = line[index - channels] if index >= channels else 0
            up = previous[index]
            upper_left = previous[index - channels] if index >= channels else 0
            if filter_type == 1:
                line[index] = (line[index] + left) & 255
            elif filter_type == 2:
                line[index] = (line[index] + up) & 255
            elif filter_type == 3:
                line[index] = (line[index] + (left + up) // 2) & 255
            elif filter_type == 4:
                estimate = left + up - upper_left
                pa, pb, pc = abs(estimate - left), abs(estimate - up), abs(estimate - upper_left)
                predictor = left if (pa <= pb and pa <= pc) else (up if pb <= pc else upper_left)
                line[index] = (line[index] + predictor) & 255
        for column in range(width):
            sample = line[column * channels:(column + 1) * channels]
            if color_type == 6:
                pixels.append(tuple(sample))  # type: ignore[arg-type]
            elif color_type == 2:
                pixels.append((sample[0], sample[1], sample[2], 255))
            elif color_type == 4:
                pixels.append((sample[0], sample[0], sample[0], sample[1]))
            else:
                pixels.append((sample[0], sample[0], sample[0], 255))
        previous = line
    return width, height, pixels


class BrandLibraryTests(unittest.TestCase):
    def test_master_artwork_is_committed(self):
        for relative in (
            "PlugScribe-app-icon.svg",
            "PlugScribe-app-icon-macos.svg",
            "PlugScribe-app-icon-macos-micro.svg",
            "PlugScribe-menu-icon.svg",
            "PlugScribe-micro.svg",
        ):
            self.assertTrue((BRAND / relative).is_file(), f"missing brand master {relative}")
        iconset = BRAND / "PlugScribe.iconset"
        self.assertTrue(iconset.is_dir())
        for name in (
            "icon_16x16.png", "icon_16x16@2x.png", "icon_32x32.png", "icon_32x32@2x.png",
            "icon_128x128.png", "icon_128x128@2x.png", "icon_256x256.png", "icon_256x256@2x.png",
            "icon_512x512.png", "icon_512x512@2x.png",
        ):
            self.assertTrue((iconset / name).is_file(), f"missing iconset frame {name}")

    def test_mark_and_app_bitmaps_are_committed(self):
        for colour in ("Blue", "Ink", "White"):
            self.assertTrue((BRAND / "mark" / f"Mark-{colour}.svg").is_file())
            for size in (32, 64, 256):
                self.assertTrue((BRAND / "mark" / f"Mark-{colour}-{size}.png").is_file())
        for size in (16, 20, 24, 28, 32, 40, 48, 64, 96, 128, 180, 192, 256, 512, 1024):
            self.assertTrue((BRAND / "app" / f"PlugScribe-{size}.png").is_file())

    def test_iconset_matches_the_padded_master(self):
        """The shipped iconset must not drift away from the design masters.

        The 16px frame uses the tightened Micro artwork; every other frame is
        a plain render of the padded master.
        """
        rsvg = shutil.which("rsvg-convert")
        if not rsvg:
            self.skipTest("rsvg-convert is not available")
        master = BRAND / "PlugScribe-app-icon-macos.svg"
        micro = BRAND / "PlugScribe-app-icon-macos-micro.svg"
        frames = (
            ("icon_16x16.png", 16, micro),
            ("icon_16x16@2x.png", 32, master),
            ("icon_32x32.png", 32, master),
            ("icon_32x32@2x.png", 64, master),
            ("icon_128x128.png", 128, master),
            ("icon_128x128@2x.png", 256, master),
            ("icon_256x256.png", 256, master),
            ("icon_256x256@2x.png", 512, master),
            ("icon_512x512.png", 512, master),
            ("icon_512x512@2x.png", 1024, master),
        )
        with tempfile.TemporaryDirectory() as directory:
            rendered = Path(directory) / "frame.png"
            for name, size, source in frames:
                subprocess.run([rsvg, "-w", str(size), "-h", str(size), "-o", str(rendered), str(source)], check=True)
                width, height, produced = read_png(rendered)
                expected_width, expected_height, expected = read_png(BRAND / "PlugScribe.iconset" / name)
                self.assertEqual((width, height), (expected_width, expected_height), name)
                differing = sum(
                    1 for left, right in zip(produced, expected)
                    if max(abs(left[index] - right[index]) for index in range(4)) > 8
                )
                self.assertLess(differing / max(len(expected), 1), 0.02, f"{name} drifted from the master")

    def test_small_bitmaps_use_the_micro_artwork(self):
        """16 and 20 pixel bitmaps use the tightened Micro geometry."""
        rsvg = shutil.which("rsvg-convert")
        if not rsvg:
            self.skipTest("rsvg-convert is not available")
        micro = BRAND / "PlugScribe-micro.svg"
        with tempfile.TemporaryDirectory() as directory:
            rendered = Path(directory) / "frame.png"
            for size in (16, 20):
                subprocess.run([rsvg, "-w", str(size), "-h", str(size), "-o", str(rendered), str(micro)], check=True)
                _, _, produced = read_png(rendered)
                _, _, expected = read_png(BRAND / "app" / f"PlugScribe-{size}.png")
                differing = sum(
                    1 for left, right in zip(produced, expected)
                    if max(abs(left[index] - right[index]) for index in range(4)) > 8
                )
                self.assertLess(differing / max(len(expected), 1), 0.02, f"PlugScribe-{size}.png drifted")

    def test_menu_bar_artwork_is_a_pure_black_mask(self):
        """A coloured pixel would be flattened by template=YES in the menu bar."""
        for state in TRAY_STATES:
            for size in TRAY_ICON_SIZES:
                path = BRAND / "tray/macos" / f"{state}-{size}.png"
                self.assertTrue(path.is_file(), f"missing menu bar icon {path.name}")
                width, height, pixels = read_png(path)
                self.assertEqual((width, height), (size, size), path.name)
                coloured = [pixel for pixel in pixels if pixel[3] > 8 and not (pixel[0] == pixel[1] == pixel[2])]
                self.assertEqual(coloured, [], f"{path.name} must be a pure black mask")


class WindowsIconTests(unittest.TestCase):
    def test_icon_files_are_identical_and_carry_every_scale(self):
        windows = ROOT / "packaging/windows"
        first = (windows / "PlugScribe.ico").read_bytes()
        second = (windows / "PlugScribe.Shell/assets/PlugScribe.ico").read_bytes()
        self.assertEqual(first, second, "the two Windows icon files must stay byte identical")
        _, kind, count = struct.unpack("<HHH", first[:6])
        self.assertEqual(kind, 1)
        self.assertGreaterEqual(count, 9)
        sizes = set()
        for index in range(count):
            offset = 6 + index * 16
            width, height = struct.unpack("<BB", first[offset:offset + 2])
            sizes.add(width or 256)
            self.assertEqual(width or 256, height or 256)
        self.assertTrue({16, 20, 24, 32, 40, 48, 64, 128, 256}.issubset(sizes), sizes)

    def test_installer_declares_the_brand_icons(self):
        installer = (ROOT / "packaging/windows/installer.iss").read_text(encoding="utf-8")
        self.assertIn("SetupIconFile=PlugScribe.ico", installer)
        self.assertIn("UninstallDisplayIcon={app}\\assets\\PlugScribe.ico", installer)
        self.assertIn('Source: "..\\..\\assets\\tray\\windows\\*.ico"; DestDir: "{app}\\shell\\assets\\tray"', installer)
        # The shortcuts keep their existing targets and optional desktop entry.
        self.assertIn('IconFilename: "{app}\\assets\\PlugScribe.ico"', installer)
        self.assertIn("Tasks: desktopicon", installer)

    def test_shell_project_flattens_the_tray_icons(self):
        project = (ROOT / "packaging/windows/PlugScribe.Shell/PlugScribe.Shell.csproj").read_text(encoding="utf-8")
        self.assertIn("<ApplicationIcon>assets\\PlugScribe.ico</ApplicationIcon>", project)
        self.assertIn("assets\\tray\\windows\\*.ico", project)
        self.assertIn('Link="assets\\tray\\%(Filename)%(Extension)"', project)

    def test_every_tray_state_ships_a_windows_icon(self):
        tray = ROOT / "assets/tray/windows"
        for state in TRAY_STATES:
            self.assertTrue((tray / f"{state}.ico").is_file(), f"missing tray icon for {state}")
            self.assertTrue((tray / f"{state}.svg").is_file(), f"missing tray vector for {state}")

    def test_shell_reads_the_tray_icons_from_the_output_directory(self):
        shell = (ROOT / "packaging/windows/PlugScribe.Shell/Program.cs").read_text(encoding="utf-8")
        self.assertIn('Path.Combine(AppContext.BaseDirectory, "assets", "tray", state + ".ico")', shell)
        self.assertIn("SetTrayState", shell)
        for state in SHELL_STATES:
            self.assertIn(f'"{state}"', shell)


class MacOSIconTests(unittest.TestCase):
    def test_builder_copies_the_menu_bar_state_icons(self):
        with tempfile.TemporaryDirectory() as directory:
            resources = Path(directory)
            BUILD_APP.build_tray_icons(resources)
            target = resources / "PlugScribeTray"
            for state in TRAY_STATES:
                for size in TRAY_ICON_SIZES:
                    self.assertTrue((target / f"{state}-{size}.png").is_file())
            self.assertEqual(len(list(target.iterdir())), len(TRAY_STATES) * len(TRAY_ICON_SIZES))

    def test_release_gate_reports_missing_brand_icons(self):
        with tempfile.TemporaryDirectory() as directory:
            app = Path(directory) / "PlugScribe.app"
            resources = app / "Contents/Resources"
            resources.mkdir(parents=True)
            missing = AUDIT.missing_brand_icons(app)
            self.assertIn(str(Path("Contents") / "Resources" / "PlugScribe.icns"), missing)
            self.assertIn(str(Path("Contents") / "Resources" / "PlugScribeMenu.png"), missing)
            self.assertIn(str(Path("Contents") / "Resources" / "PlugScribeTray" / "idle-18.png"), missing)
            (resources / "PlugScribe.icns").write_bytes(b"icns")
            (resources / "PlugScribeMenu.png").write_bytes(b"png")
            BUILD_APP.build_tray_icons(resources)
            self.assertEqual(AUDIT.missing_brand_icons(app), [])

    def test_launcher_uses_template_images_for_every_state(self):
        launcher = (ROOT / "packaging/macos/launcher.m").read_text(encoding="utf-8")
        self.assertIn("setTemplate:YES", launcher)
        self.assertIn("PlugScribeTray", launcher)
        self.assertIn('inDirectory:@"PlugScribeTray"', launcher)
        # The status line text survives the icon swap.
        self.assertIn("statusTextForKey:", launcher)
        self.assertIn('imageWithSystemSymbolName:@"waveform"', launcher)


class FrontendIconTests(unittest.TestCase):
    def test_brand_mark_renders_the_shipped_artwork(self):
        master = (BRAND / "PlugScribe-app-icon.svg").read_text(encoding="utf-8")
        component = (ROOT / "frontend/src/components/brand-mark.tsx").read_text(encoding="utf-8")
        for fragment in re.findall(r'd="([^"]+)"', master):
            self.assertIn(fragment, component, "the brand mark must follow the master artwork")
        for rect in re.findall(r'<rect x="([\d.]+)" y="([\d.]+)" width="([\d.]+)" height="([\d.]+)"', master):
            self.assertIn(f'x="{rect[0]}" y="{rect[1]}" width="{rect[2]}" height="{rect[3]}"', component)
        self.assertIn('fill="#3865e8"', component)
        self.assertIn('viewBox="0 0 100 100"', component)

    def test_favicons_are_committed_and_linked(self):
        public = ROOT / "frontend/public"
        for name in ("favicon.svg", "favicon.ico", "apple-touch-icon.png", "PlugScribe-180.png", "PlugScribe-192.png", "PlugScribe-512.png"):
            self.assertTrue((public / name).is_file(), f"missing favicon {name}")
        html = (ROOT / "frontend/index.html").read_text(encoding="utf-8")
        self.assertIn('href="/favicon.svg"', html)
        self.assertIn('href="/favicon.ico"', html)
        self.assertIn('href="/apple-touch-icon.png"', html)
        static = ROOT / "plugscribe/static"
        for name in ("favicon.svg", "favicon.ico", "apple-touch-icon.png", "PlugScribe-180.png", "PlugScribe-192.png", "PlugScribe-512.png"):
            self.assertTrue((static / name).is_file(), f"the built bundle is missing {name}")

    def test_social_preview_uses_the_new_artwork(self):
        for relative in ("assets/social-preview.svg", "assets/readme/hero-en.svg"):
            text = (ROOT / relative).read_text(encoding="utf-8")
            self.assertNotIn("#2446ac", text)
            self.assertNotIn("M7.25 3.75v4.5", text)
            self.assertIn("#3865e8", text)


class RootStaticAssetTests(unittest.TestCase):
    """The backend serves a fixed allow list of brand assets from the root."""

    class _Service:
        def runtime(self):
            return {"release_version": "0.0.0-test"}

        def snapshot(self):
            return {"summary": {"active": 0}}

    def _serve(self):
        from plugscribe.ui import create_server

        try:
            server = create_server(self._Service(), host="127.0.0.1", port=0)
        except PermissionError as error:
            self.skipTest(f"the sandbox does not allow listening on a loopback port: {error}")
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server

    def test_brand_assets_are_served_with_the_right_content_type(self):
        from plugscribe.ui import ROOT_STATIC_ASSETS

        server = self._serve()
        base = f"http://127.0.0.1:{server.server_port}"
        for path, content_type in ROOT_STATIC_ASSETS.items():
            with urllib.request.urlopen(base + path) as response:
                self.assertEqual(response.status, 200, path)
                self.assertEqual(response.headers["Content-Type"], content_type, path)
                self.assertGreater(len(response.read()), 0, path)
        self.assertEqual(ROOT_STATIC_ASSETS["/favicon.svg"], "image/svg+xml")
        self.assertEqual(ROOT_STATIC_ASSETS["/favicon.ico"], "image/x-icon")

    def test_files_outside_the_allow_list_stay_unreachable(self):
        server = self._serve()
        base = f"http://127.0.0.1:{server.server_port}"
        for path in ("/index.html", "/assets/index.html", "/../plugscribe/ui.py"):
            with self.assertRaises(urllib.error.HTTPError) as caught:
                urllib.request.urlopen(base + path)
            self.assertEqual(caught.exception.code, 404, path)

    def test_runtime_endpoint_answers_with_one_response(self):
        """A missing return used to append a second 404 to the runtime reply."""
        server = self._serve()
        with socket.create_connection(("127.0.0.1", server.server_port), timeout=10) as connection:
            connection.sendall(
                b"GET /api/runtime HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n"
            )
            payload = b""
            while True:
                chunk = connection.recv(65536)
                if not chunk:
                    break
                payload += chunk
        self.assertEqual(payload.count(b"HTTP/1."), 1, payload[:400])
        body = payload.split(b"\r\n\r\n", 1)[1]
        self.assertEqual(json.loads(body)["release_version"], "0.0.0-test")


if __name__ == "__main__":
    unittest.main()

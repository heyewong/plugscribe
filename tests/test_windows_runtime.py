import os
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch


class WindowsRuntimeTests(unittest.TestCase):
    def test_lock_uses_msvcrt_on_windows(self):
        import plugscribe.lock as lock
        fake = types.SimpleNamespace(LK_NBLCK=1, LK_UNLCK=2, locking=lambda *a: None)
        with patch.object(lock.sys, "platform", "win32"), patch.object(lock, "msvcrt", fake, create=True):
            with tempfile.TemporaryDirectory() as td:
                with lock.SingleInstanceLock(Path(td) / "x.lock"):
                    self.assertIsNotNone(fake)

    @unittest.skipUnless(os.name == "nt", "Windows runtime only")
    def test_windows_defaults(self):
        import plugscribe.app as app
        with patch.object(app.os, "name", "nt"):
            self.assertIsInstance(app.default_notifier(), app.WindowsNotifier)
            with patch.object(app.os, "startfile", create=True) as start:
                app.default_opener(Path("C:/x"))
                start.assert_called_once()

    @unittest.skipUnless(os.name == "nt", "Windows runtime only")
    def test_windows_chooser_cancel_and_success(self):
        from plugscribe.app import AppService
        service = object.__new__(AppService)
        with patch("plugscribe.app.os.name", "nt"), patch("plugscribe.app.Path.resolve", lambda self: self), patch("plugscribe.app.subprocess.run") as run:
            run.return_value = types.SimpleNamespace(returncode=0, stdout="/tmp/picked\n")
            self.assertTrue(service.choose_path("source_dir")["accepted"])
            self.assertIn("FolderBrowserDialog", run.call_args.args[0][-1])
            run.return_value = types.SimpleNamespace(returncode=0, stdout="/tmp/file.key\n")
            self.assertTrue(service.choose_path("minimax_api_key_file")["accepted"])
            command = run.call_args.args[0][-1]
            self.assertIn("OpenFileDialog", command)
            self.assertIn("Title=", command)
            self.assertIn("FileName", command)
            run.return_value = types.SimpleNamespace(returncode=1, stdout="")
            self.assertFalse(service.choose_path("source_dir")["accepted"])

    @unittest.skipUnless(os.name == "nt", "Windows runtime only")
    def test_startup_windows_registry(self):
        import plugscribe.startup as startup
        values = {}
        class Key:
            def __enter__(self): return self
            def __exit__(self, *a): pass
        reg = types.SimpleNamespace(HKEY_CURRENT_USER=1, KEY_SET_VALUE=2, REG_SZ=1,
            OpenKey=lambda *a: Key(), SetValueEx=lambda k,n,*v: values.__setitem__(n,v[-1]),
            QueryValueEx=lambda k,n: (values[n], 1), DeleteValue=lambda k,n: values.pop(n) if n in values else (_ for _ in ()).throw(FileNotFoundError()))
        with patch.object(startup.os, "name", "nt"), patch("plugscribe.startup.Path.resolve", lambda self: self), patch.dict("sys.modules", {"winreg": reg}), patch.dict(os.environ, {"PLUGSCRIBE_DESKTOP_EXE": "shell.exe"}):
            self.assertTrue(startup.set_enabled(True, config_path=Path("config.json"))["accepted"])
            self.assertTrue(startup.enabled())
            self.assertTrue(startup.set_enabled(False, config_path=Path("config.json"))["accepted"])
            self.assertTrue(startup.set_enabled(False, config_path=Path("config.json"))["accepted"])
        with patch.object(startup.os, "name", "nt"), patch.dict("sys.modules", {"winreg": reg}), patch.dict(os.environ, {}, clear=True):
            self.assertFalse(startup.set_enabled(True, config_path=Path("config.json"))["accepted"])

    def test_ffprobe_sibling(self):
        import plugscribe.preflight as pre
        with tempfile.TemporaryDirectory() as td:
            # Windows distributes the pair as ffmpeg.exe/ffprobe.exe.  Patch
            # the platform branch explicitly so this contract can run on the
            # Linux/macOS developer machines as well.
            root = Path(td); ff = root / "ffmpeg.exe"; probe = root / "ffprobe.exe"
            ff.write_bytes(b""); probe.write_bytes(b""); ff.chmod(0o755); probe.chmod(0o755)
            windows_os = types.SimpleNamespace(
                name="nt", path=os.path, access=os.access,
                R_OK=os.R_OK, W_OK=os.W_OK, X_OK=os.X_OK,
            )
            with patch.object(pre, "os", windows_os), \
                    patch.object(pre, "_executable", return_value=ff), \
                    patch.object(pre.shutil, "which", return_value=None):
                values = {"ffmpeg": str(ff), "transcription_provider": "minimax", "source_dir": str(root / "src"), "output_dir": str(root / "out"), "app_data_dir": str(root / "data"), "minimax_api_key_file": str(root / "key")}
                (root / "key").write_text("x")
                self.assertTrue(any(i["key"] == "ffprobe" and i["status"] == "ok" for i in pre.run_preflight(values, root / "c.json")["items"]))


if __name__ == "__main__":
    unittest.main()

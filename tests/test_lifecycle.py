from __future__ import annotations

import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from plugscribe.app import AppService
from plugscribe.config import Config
from plugscribe.credentials import MemoryCredentialStore
from plugscribe import desktop_exit
from plugscribe.pipeline import Pipeline
from plugscribe.ui import create_server


class LifecycleEndpointTests(unittest.TestCase):
    def test_exit_endpoint_requires_local_token_and_shutdowns_server(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source"
            source.mkdir()
            config = Config(source_dir=source, output_dir=root / "output", app_data_dir=root / "app-data", model_path=root / "model.bin")
            service = AppService(
                root / "config.json",
                initial_config=config,
                pipeline_factory=lambda value: Pipeline(value, transcriber=object()),
                credential_store=MemoryCredentialStore(),
            )
            try:
                server = create_server(service, host="127.0.0.1", port=0)
            except PermissionError as error:
                self.skipTest(f"当前测试沙箱禁止本地监听：{error}")
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            url = f"http://127.0.0.1:{server.server_port}/api/lifecycle/exit"
            request = urllib.request.Request(url, data=b"{}", method="POST", headers={"Content-Type": "application/json"})
            with self.assertRaises(urllib.error.HTTPError) as error:
                urllib.request.urlopen(request, timeout=2)
            self.assertEqual(error.exception.code, 403)

            body = json.dumps({"confirm": False}).encode()
            authorized = urllib.request.Request(
                url,
                data=body,
                method="POST",
                headers={
                    "Content-Type": "application/json",
                    "Host": f"127.0.0.1:{server.server_port}",
                    "X-PlugScribe-Token": server.plugscribe_token,
                },
            )
            with urllib.request.urlopen(authorized, timeout=2) as response:
                payload = json.loads(response.read())
            self.assertTrue(payload["accepted"])
            thread.join(timeout=2)
            self.assertFalse(thread.is_alive())
            server.server_close()
            service.stop()


class UserExitMarkerTests(unittest.TestCase):
    def test_marker_round_trip(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.assertIsNone(desktop_exit.read_marker(root))
            desktop_exit.write_marker(root, pid=4321)
            marker = desktop_exit.read_marker(root)
            self.assertEqual(marker["pid"], 4321)
            desktop_exit.clear_marker(root)
            self.assertIsNone(desktop_exit.read_marker(root))

    def test_explicit_exit_marks_the_shell_and_the_next_start_clears_it(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source"
            source.mkdir()
            app_data = root / "app-data"
            config = Config(source_dir=source, output_dir=root / "output", app_data_dir=app_data, model_path=root / "model.bin")
            service = AppService(
                root / "config.json",
                initial_config=config,
                pipeline_factory=lambda value: Pipeline(value, transcriber=object()),
                credential_store=MemoryCredentialStore(),
            )
            try:
                result = service.request_exit(confirm=True)
                self.assertTrue(result["accepted"])
                self.assertIsNotNone(desktop_exit.read_marker(app_data))
                service.start()
                self.assertIsNone(desktop_exit.read_marker(app_data))
            finally:
                service.stop()

    def test_unconfirmed_exit_does_not_leave_a_marker(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source"
            source.mkdir()
            app_data = root / "app-data"
            config = Config(source_dir=source, output_dir=root / "output", app_data_dir=app_data, model_path=root / "model.bin")
            service = AppService(
                root / "config.json",
                initial_config=config,
                pipeline_factory=lambda value: Pipeline(value, transcriber=object()),
                credential_store=MemoryCredentialStore(),
            )
            try:
                database = service.database
                database.create_task({
                    "id": "active-task",
                    "content_hash": "hash-active",
                    "original_filename": "a.wav",
                    "source_path": str(source / "a.wav"),
                    "source_size": 1,
                    "source_mtime_ns": 1,
                    "source_mtime": "2026-01-01T00:00:00+00:00",
                    "discovered_at": "2026-01-01T00:00:00+00:00",
                    "stage": "transcribing",
                    "status": "running",
                    "created_at": "2026-01-01T00:00:00+00:00",
                    "updated_at": "2026-01-01T00:00:00+00:00",
                })
                result = service.request_exit(confirm=False)
                self.assertFalse(result["accepted"])
                self.assertTrue(result["requires_confirmation"])
                self.assertIsNone(desktop_exit.read_marker(app_data))
            finally:
                service.stop()


if __name__ == "__main__":
    unittest.main()

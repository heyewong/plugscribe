from __future__ import annotations

import hashlib
import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from plugscribe.app import AppService
from plugscribe.config import Config
from plugscribe.credentials import MemoryCredentialStore
from plugscribe.db import Database
from plugscribe.pipeline import Pipeline
from plugscribe.references import (
    LibraryIdentityError,
    LibraryMismatchError,
    is_valid_library_id,
    new_library_id,
    parse_recording_ref,
    parse_time_anchor,
    format_recording_permalink,
    format_recording_ref,
    resolve_recording_ref,
)
from plugscribe.ui import _recording_anchor_suffix, create_server


KEY = "a" * 64
LIBRARY = "v_0123456789"


class RecordingRefParserTests(unittest.TestCase):
    def test_canonical_scheme_library_and_bare_key_forms(self):
        parsed = parse_recording_ref(f"ps:{LIBRARY}:{KEY}")
        self.assertEqual(parsed.library_id, LIBRARY)
        self.assertEqual(parsed.recording_key, KEY)
        self.assertEqual(parsed.ref, f"ps:{LIBRARY}:{KEY}")

        without_scheme = parse_recording_ref(f"{LIBRARY}:{KEY}")
        self.assertEqual(without_scheme.library_id, LIBRARY)
        bare = parse_recording_ref(KEY)
        self.assertIsNone(bare.library_id)
        self.assertEqual(bare.recording_key, KEY)

    def test_urls_and_malformed_values_are_rejected(self):
        bad_values = [
            f"http://plugscribe.internal/v/{LIBRARY}/r/{KEY}",
            f"https://plugscribe.internal/v/{LIBRARY}/r/{KEY}",
            f"ps:{LIBRARY}:{KEY}:extra",
            f"ps:{LIBRARY}",
            f"ps:{LIBRARY}:{KEY[:63]}",
            f"ps:{LIBRARY}:{KEY.upper()}",
            f"ps:v_000000000I:{KEY}",
            f"ps:v_000000000:{KEY}",
            f"ps:{LIBRARY}:/{KEY}",
            "",
        ]
        for value in bad_values:
            with self.subTest(value=value), self.assertRaises(ValueError):
                parse_recording_ref(value)

    def test_resolve_enforces_the_current_library_scope(self):
        self.assertEqual(resolve_recording_ref(KEY, LIBRARY).library_id, LIBRARY)
        self.assertEqual(resolve_recording_ref(f"ps:{LIBRARY}:{KEY}", LIBRARY).library_id, LIBRARY)
        with self.assertRaises(LibraryMismatchError) as caught:
            resolve_recording_ref(f"ps:v_0000000000:{KEY}", LIBRARY)
        self.assertEqual(caught.exception.requested_library_id, "v_0000000000")
        self.assertEqual(caught.exception.current_library_id, LIBRARY)

    def test_library_id_shape_and_fresh_ids(self):
        self.assertTrue(is_valid_library_id(new_library_id()))
        self.assertTrue(is_valid_library_id(LIBRARY))
        self.assertFalse(is_valid_library_id("v_000000000I"))
        self.assertEqual(len(new_library_id()), len("v_") + 10)
        self.assertNotEqual(new_library_id(), new_library_id())

    def test_permalink_adds_only_the_validated_time_anchor(self):
        self.assertEqual(
            format_recording_permalink(LIBRARY, KEY),
            f"http://plugscribe.internal/v/{LIBRARY}/r/{KEY}",
        )
        self.assertEqual(
            format_recording_permalink(LIBRARY, KEY, start_ms=142500, end_ms=150000),
            f"http://plugscribe.internal/v/{LIBRARY}/r/{KEY}?t=142.5&end=150",
        )
        self.assertAlmostEqual(parse_time_anchor("142.5"), 142.5)
        for bad in ("-1", "1.2345", "nan", "1e3", ""):
            with self.assertRaises(ValueError):
                parse_time_anchor(bad)

    def test_time_anchor_suffix_is_ignored_for_invalid_or_out_of_range_values(self):
        self.assertEqual(_recording_anchor_suffix("t=12.5", 300), "&t=12.5")
        self.assertEqual(_recording_anchor_suffix("t=12.5&end=20", 300), "&t=12.5&end=20")
        for raw in ("t=abc", "t=-5", "t=999999999", "t=12.1234", "t=12.5&end=999"):
            with self.subTest(raw=raw):
                self.assertEqual(_recording_anchor_suffix(raw, 300), "&t=12.5" if raw.endswith("end=999") else "")
        # A duration is required before an anchor is accepted.
        self.assertEqual(_recording_anchor_suffix("t=12.5", None), "")


class LibraryIdentityTests(unittest.TestCase):
    def test_library_id_is_created_once_in_state_and_backup(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "plugscribe.sqlite3"
            database = Database(path)
            value = database.get_state("library_id")
            self.assertTrue(is_valid_library_id(value))
            self.assertEqual(json.loads((Path(directory) / "library.json").read_text())["library_id"], value)
            self.assertEqual(Database(path).get_state("library_id"), value)

    def test_missing_state_is_restored_from_the_backup_and_missing_backup_recreated(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "plugscribe.sqlite3"
            database = Database(path)
            value = database.get_state("library_id")
            with database.connection() as connection:
                connection.execute("DELETE FROM app_state WHERE key='library_id'")
            self.assertEqual(Database(path).get_state("library_id"), value)

            (Path(directory) / "library.json").unlink()
            self.assertEqual(Database(path).get_state("library_id"), value)
            self.assertEqual(json.loads((Path(directory) / "library.json").read_text())["library_id"], value)

    def test_conflicting_state_and_backup_fail_loudly(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "plugscribe.sqlite3"
            Database(path)
            other = new_library_id()
            if other == Database(path).get_state("library_id"):
                other = new_library_id()
            (Path(directory) / "library.json").write_text(json.dumps({"library_id": other}))
            with self.assertRaises(LibraryIdentityError):
                Database(path)


class RecordingReferenceApiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        (self.root / "source").mkdir()
        config = Config(
            source_dir=self.root / "source",
            output_dir=self.root / "output",
            app_data_dir=self.root / "app-data",
            model_path=self.root / "model.bin",
        )
        self.service = AppService(
            self.root / "config.json",
            initial_config=config,
            pipeline_factory=lambda value: Pipeline(value, transcriber=object()),
            credential_store=MemoryCredentialStore(),
            notifier=lambda *_args: None,
        )
        self.database = self.service.database
        self.library_id = self.database.get_state("library_id")
        self.key = hashlib.sha256(b"reference test audio").hexdigest()
        self.now = "2026-12-23T00:00:00+08:00"
        self.database.create_task({
            "id": "task-1",
            "content_hash": self.key,
            "original_filename": "meeting.mp3",
            "source_path": str(self.root / "source" / "meeting.mp3"),
            "source_size": 10,
            "source_mtime_ns": 1,
            "source_mtime": self.now,
            "discovered_at": self.now,
            "imported_at": self.now,
            "imported_path": str(self.root / "app-data" / "inbox" / f"{self.key}.mp3"),
            "stage": "completed",
            "status": "succeeded",
            "duration_seconds": 300.0,
            "created_at": self.now,
            "updated_at": self.now,
        })
        try:
            self.server = create_server(self.service, host="127.0.0.1", port=0)
        except PermissionError as error:
            self.service.stop()
            self.temp.cleanup()
            self.skipTest(f"当前测试沙箱不允许绑定本地端口：{error}")
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.service.stop()
        self.temp.cleanup()

    def request(self, path: str):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=2)
        try:
            connection.request("GET", path)
            response = connection.getresponse()
            body = response.read()
            return response.status, response.getheader("Location"), body
        finally:
            connection.close()

    def test_recording_dto_exposes_the_full_contract(self):
        recording = self.service.recording("task-1")
        self.assertEqual(recording["library_id"], self.library_id)
        self.assertEqual(recording["recording_key"], self.key)
        self.assertEqual(recording["ref"], f"ps:{self.library_id}:{self.key}")
        self.assertEqual(recording["permalink"], f"http://plugscribe.internal/v/{self.library_id}/r/{self.key}")

    @patch("plugscribe.ui._audio_duration", return_value=300.0)
    def test_v_route_redirects_with_time_anchor(self, _audio_duration):
        status, location, body = self.request(f"/v/{self.library_id}/r/{self.key}")
        self.assertEqual(status, 302)
        self.assertEqual(location, f"/#recording={self.library_id}:{self.key}")

        status, location, body = self.request(f"/v/{self.library_id}/r/{self.key}?t=142.5&end=150.0")
        self.assertEqual(status, 302)
        self.assertEqual(location, f"/#recording={self.library_id}:{self.key}&t=142.5&end=150")

        status, location, body = self.request(f"/v/{self.library_id}/r/{self.key}?t=oops")
        self.assertEqual(status, 302)
        self.assertEqual(location, f"/#recording={self.library_id}:{self.key}")

        status, location, body = self.request(f"/v/{self.library_id}/r/{self.key}?t=400")
        self.assertEqual(status, 302)
        self.assertEqual(location, f"/#recording={self.library_id}:{self.key}")

    @patch("plugscribe.ui._audio_duration", return_value=20.0)
    def test_time_anchor_uses_audio_length_not_processing_seconds(self, _audio_duration):
        # The legacy column tasks.duration_seconds is processing time.  A
        # transcript may run much longer than that and must still accept t=.
        self.database.update_task("task-1", duration_seconds=9999.0)
        status, location, _body = self.request(f"/v/{self.library_id}/r/{self.key}?t=15")
        self.assertEqual(status, 302)
        self.assertEqual(location, f"/#recording={self.library_id}:{self.key}&t=15")
        status, location, _body = self.request(f"/v/{self.library_id}/r/{self.key}?t=30")
        self.assertEqual(status, 302)
        self.assertEqual(location, f"/#recording={self.library_id}:{self.key}")

    def test_wrong_library_is_rejected_before_lookup(self):
        other = new_library_id()
        while other == self.library_id:
            other = new_library_id()
        with patch.object(self.database, "task_by_hash", side_effect=AssertionError("must not query")):
            status, _location, body = self.request(f"/v/{other}/r/{self.key}")
        self.assertEqual(status, 421)
        payload = json.loads(body)
        self.assertEqual(payload["error"], "library_not_on_this_node")
        self.assertEqual(payload["requested_library_id"], other)
        self.assertEqual(payload["current_library_id"], self.library_id)
        self.assertNotIn(b"meeting.mp3", body)

    def test_by_key_api_returns_ref_and_rejects_wrong_library(self):
        status, _location, body = self.request(f"/api/recordings/by-key/{self.key}")
        self.assertEqual(status, 200)
        payload = json.loads(body)
        self.assertEqual(payload["ref"], f"ps:{self.library_id}:{self.key}")
        self.assertEqual(payload["library_id"], self.library_id)

        other = new_library_id()
        while other == self.library_id:
            other = new_library_id()
        status, _location, body = self.request(f"/api/recordings/by-key/{self.key}?library_id={other}")
        self.assertEqual(status, 421)
        self.assertEqual(json.loads(body)["error"], "library_not_on_this_node")
        self.assertNotIn(b"meeting.mp3", body)

        status, _location, _body = self.request(f"/api/recordings/by-key/{'b' * 64}")
        self.assertEqual(status, 404)

    def test_v1_library_scoped_api_path_checks_library_id(self):
        path = f"/api/v1/libraries/{self.library_id}/recordings/{self.key}"
        status, _location, body = self.request(path)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["ref"], f"ps:{self.library_id}:{self.key}")
        status, _location, body = self.request(f"/api/v1/libraries/v_0000000000/recordings/{self.key}")
        self.assertEqual(status, 421)
        self.assertNotIn(b"meeting.mp3", body)

    def test_snapshot_carries_library_id_and_task_ref(self):
        snapshot = self.service.snapshot()
        self.assertEqual(snapshot["library_id"], self.library_id)
        self.assertEqual(snapshot["tasks"][0]["ref"], f"ps:{self.library_id}:{self.key}")

    def test_markdown_export_embeds_source_ref(self):
        from plugscribe.export import Exporter

        result = self.root / "result.json"
        result.write_text(json.dumps({"text": "hi", "segments": []}), encoding="utf-8")
        with self.database.connection() as connection:
            connection.execute("UPDATE tasks SET result_path=? WHERE id='task-1'", (str(result),))
            connection.commit()
        from plugscribe.util import file_hash
        task = self.database.task_by_id("task-1")
        audio = Path(task["imported_path"])
        audio.parent.mkdir(parents=True, exist_ok=True)
        audio.write_bytes(b"reference test audio")
        exported = Exporter(self.root / "out", formats={"markdown"}, library_id=self.library_id).export(task, {"text": "hi", "segments": []})
        markdown = Path(exported["markdown_path"]).read_text(encoding="utf-8")
        self.assertTrue(markdown.startswith(f"---\nsource_ref: ps:{self.library_id}:{self.key}\n---\n"))


if __name__ == "__main__":
    unittest.main()

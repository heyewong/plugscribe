import json
import tempfile
import unittest
from pathlib import Path

from plugscribe.diarization import EMBEDDING_SHA256
from plugscribe.diarization import LocalDiarizer
from plugscribe.util import atomic_write_json
from plugscribe.voiceprints import Voiceprints, clean_windows, normalize
from unittest.mock import patch
from types import SimpleNamespace


class VoiceprintTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.voices = Voiceprints(Path(self.temp.name))
        self.hash = "a" * 64
        self.a = [normalize([1, 0, 0])] * 3
        self.b = [normalize([0, 1, 0])] * 3
        path = self.voices.cache_path(self.hash)
        path.parent.mkdir(parents=True)
        atomic_write_json(path, {"embedding_model": EMBEDDING_SHA256, "vectors": {"S1": self.a, "S2": self.b}})
        self.payload = {"content_hash": self.hash, "speaker_names": {"S1": "宝爷", "S2": "黄河"},
                        "segments": [{"speaker": "S1"}, {"speaker": "S2"}]}

    def tearDown(self):
        self.temp.cleanup()

    def test_cross_recording_identity_rejects_unknown_and_does_not_learn_automatically(self):
        self.voices.enroll(self.payload, "S1")
        self.voices.enroll(self.payload, "S2")
        before = self.voices.registry.read_bytes()
        matches = self.voices.identify({"new_a": self.a, "new_b": self.b, "unknown": [[0, 0, 1]] * 3})
        self.assertEqual({k: m["name"] for k, m in matches.items()}, {"new_a": "宝爷", "new_b": "黄河"})
        self.assertEqual(self.voices.registry.read_bytes(), before)
        self.assertEqual(len(self.voices.list()), 2)

    def test_one_conflicting_excerpt_and_close_competitors_do_not_assign_name(self):
        self.voices.enroll(self.payload, "S1")
        self.assertEqual(self.voices.identify({"mixed": self.a[:2] + self.b[:1]}), {})
        self.payload["speaker_names"]["S2"] = "相似声音"
        path = self.voices.cache_path(self.hash)
        atomic_write_json(path, {"embedding_model": EMBEDDING_SHA256,
                                 "vectors": {"S1": self.a, "S2": [normalize([1, .1, 0])] * 3}})
        self.voices.enroll(self.payload, "S2")
        self.assertEqual(self.voices.identify({"ambiguous": self.a}), {})

    def test_enrollment_requires_name_and_consistent_clean_excerpts(self):
        unnamed = dict(self.payload, speaker_names={})
        with self.assertRaises(ValueError):
            self.voices.enroll(unnamed, "S1")
        mixed = dict(self.payload, segments=[{"speaker": "S1", "original_speaker": "S2"}, {"speaker": "S1"}])
        with self.assertRaisesRegex(ValueError, "混合"):
            self.voices.enroll(mixed, "S1")

    def test_repeat_enrollment_is_deduplicated_and_removal_stops_matching(self):
        profile_id = self.voices.enroll(self.payload, "S1")
        self.assertEqual(self.voices.enroll(self.payload, "S1"), profile_id)
        self.assertEqual(self.voices.list()[0]["recordings"], 1)
        self.voices.remove(profile_id)
        self.assertEqual(self.voices.identify({"S1": self.a}), {})

    def test_same_name_different_voice_and_model_change_are_rejected(self):
        self.voices.enroll(self.payload, "S1")
        self.payload["speaker_names"]["S2"] = "宝爷"
        with self.assertRaisesRegex(ValueError, "差异"):
            self.voices.enroll(self.payload, "S2")
        data = json.loads(self.voices.registry.read_text(encoding="utf-8"))
        data["embedding_model"] = "different"
        atomic_write_json(self.voices.registry, data)
        with self.assertRaisesRegex(ValueError, "模型"):
            self.voices.identify({"S1": self.a})

    def test_window_selection_excludes_overlap_and_short_or_repeated_excerpts(self):
        turns = [{"speaker": "S1", "start": s, "end": s + 14} for s in (0, 20, 40, 60)]
        turns += [{"speaker": "S2", "start": 4, "end": 8}, {"speaker": "S2", "start": 80, "end": 81}]
        windows = clean_windows(turns)
        self.assertEqual(set(windows), {"S1"})
        self.assertEqual(len(windows["S1"]), 3)
        self.assertTrue(all(s >= 20 for s, _ in windows["S1"]))

    def test_english_diarization_uses_stricter_cluster_threshold(self):
        chinese = LocalDiarizer(self.voices.root.parent, "ffmpeg", language="zh")._command(Path("/tmp"))
        english = LocalDiarizer(self.voices.root.parent, "ffmpeg", language="en")._command(Path("/tmp"))
        self.assertIn("--clustering.cluster-threshold=1.0", chinese)
        self.assertIn("--clustering.cluster-threshold=0.7", english)

    def test_cache_paths_cannot_escape_voiceprint_directory(self):
        with self.assertRaises(ValueError):
            self.voices.cache_path("../elsewhere")

    def test_pipeline_automatically_names_and_merges_only_matched_labels(self):
        self.voices.enroll(self.payload, "S1")
        payload = {"content_hash": "b" * 64, "text": "A B C", "processing": {}, "segments": [
            {"start": 0, "end": 8, "text": "A"}, {"start": 10, "end": 18, "text": "B"},
            {"start": 20, "end": 28, "text": "C"}]}
        output = SimpleNamespace(stdout="0.000 -- 8.000 speaker_00\n10.000 -- 18.000 speaker_01\n20.000 -- 28.000 speaker_02")
        before = self.voices.registry.read_bytes()
        with patch("plugscribe.diarization.status", return_value={"runtime_ready": True, "models_ready": True}), \
             patch("plugscribe.diarization.runtime_executable", return_value=Path("/tmp/runtime")), \
             patch("plugscribe.diarization.subprocess.run", return_value=output), \
             patch.object(Voiceprints, "extract", return_value={"S1": self.a, "S2": self.a, "S3": self.b}):
            result = LocalDiarizer(self.voices.root.parent, "ffmpeg").apply(Path("audio.mp3"), payload)
        self.assertEqual([s["speaker"] for s in result["segments"]], ["S1", "S1", "S3"])
        self.assertEqual(result["speaker_names"], {"S1": "宝爷"})
        self.assertEqual(result["processing"]["n_speakers"], 3)
        self.assertEqual(result["processing"]["n_speaker_labels"], 2)
        self.assertNotIn("speaker_labels_edited", result["processing"])
        self.assertEqual(self.voices.registry.read_bytes(), before)

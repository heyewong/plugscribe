import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from plugscribe.diarization import align_provider_speakers, assign_speakers, install_models, parse_turns
from plugscribe.transcription import Segment, _align_chunk_speakers


class SpeakerAlignmentTests(unittest.TestCase):
    def test_same_local_name_without_shared_speech_is_not_identity(self):
        previous = [Segment(0, 2, "甲在讲话", "S1")]
        current = [Segment(10, 12, "乙接着讲", "S1")]
        self.assertIsNone(_align_chunk_speakers(current, previous)[0].speaker)

    def test_both_speakers_align_over_entire_overlap(self):
        previous = [Segment(10, 12, "甲的重复语音", "S1"), Segment(16, 18, "乙的重复语音", "S2")]
        current = [Segment(10, 12, "甲的重复语音", "local2"), Segment(16, 18, "乙的重复语音", "local1")]
        self.assertEqual([s.speaker for s in _align_chunk_speakers(current, previous)], ["S1", "S2"])

    def test_overlapping_different_text_does_not_anchor(self):
        previous = [Segment(10, 12, "我正在讲这个问题", "S1")]
        current = [Segment(10, 12, "另一人同时讲话", "S2")]
        self.assertIsNone(_align_chunk_speakers(current, previous)[0].speaker)

    def test_conflicting_identity_votes_remain_unknown(self):
        previous = [Segment(10, 12, "同一句重复语音", "S1"), Segment(12, 14, "另一句重复语音", "S2")]
        current = [Segment(10, 12, "同一句重复语音", "local1"), Segment(12, 14, "另一句重复语音", "local1")]
        self.assertTrue(all(s.speaker is None for s in _align_chunk_speakers(current, previous)))

    def test_short_interjection_is_not_an_identity_anchor(self):
        self.assertIsNone(_align_chunk_speakers([Segment(1, 2, "嗯", "S2")], [Segment(1, 2, "嗯", "S1")])[0].speaker)


class LocalDiarizationTests(unittest.TestCase):
    def test_audio_verified_provider_labels_resolve_short_responses_per_chunk(self):
        anchors = [{"start": i * 3, "end": i * 3 + 2, "text": "清晰发言", "speaker": speaker,
                    "speaker_chunk": chunk, "provider_speaker": "P1", "speaker_overlap_ratio": 1}
                   for chunk, speaker in [(0, "S1"), (1, "S2")] for i in range(3)]
        short = [{"start": 10, "end": 10.2, "text": "嗯", "speaker_chunk": chunk,
                  "provider_speaker": "P1", "speaker_status": "ambiguous"} for chunk in (0, 1, 2)]
        result = align_provider_speakers(anchors + short)
        self.assertEqual([s.get("speaker") for s in result[-3:]], ["S1", "S2", None])
        self.assertEqual(short[0]["speaker_status"], "ambiguous")

    def test_inconsistent_provider_voice_is_not_used_to_fill_gaps(self):
        segments = [{"start": i * 3, "end": i * 3 + 2, "speaker": speaker,
                     "speaker_chunk": 0, "provider_speaker": "P1", "speaker_overlap_ratio": 1}
                    for i, speaker in enumerate(["S1", "S1", "S2"])]
        segments.append({"start": 10, "end": 10.2, "speaker_chunk": 0, "provider_speaker": "P1"})
        self.assertNotIn("speaker", align_provider_speakers(segments)[-1])

    def test_anchored_listener_reply_is_not_absorbed_by_longer_speaker_turn(self):
        segments = [{"start": i * 3, "end": i * 3 + 2, "speaker": "S2", "speaker_chunk": 0,
                     "provider_speaker": "listener", "speaker_overlap_ratio": 1} for i in range(3)]
        segments.append({"start": 10, "end": 10.3, "speaker": "S1", "speaker_chunk": 0,
                         "provider_speaker": "listener", "text": "嗯"})
        reply = align_provider_speakers(segments)[-1]
        self.assertEqual(reply["speaker"], "S2")
        self.assertEqual(reply["speaker_audio_label"], "S1")

    def test_colliding_provider_voices_do_not_fill_unknown_segments(self):
        anchors = [{"start": i * 3, "end": i * 3 + 2, "speaker": "S1", "speaker_chunk": 0,
                    "provider_speaker": provider, "speaker_overlap_ratio": 1}
                   for provider in ("P1", "P2") for i in range(3)]
        anchors.append({"start": 10, "end": 10.2, "speaker_chunk": 0, "provider_speaker": "P1"})
        self.assertNotIn("speaker", align_provider_speakers(anchors)[-1])

    def test_negative_and_missing_scores_are_preserved(self):
        turns = parse_turns("log line\n1.000 -- 2.000 speaker_03 confidence=-0.125\n3.000 -- 4.000 speaker_01 confidence=n/a\n5.000 -- 6.000 speaker_03 confidence=0.650")
        self.assertEqual([t["speaker"] for t in turns], ["S1", "S2", "S1"])
        self.assertEqual(turns[0]["confidence"], -0.125)
        self.assertIsNone(turns[1]["confidence"])

    def test_global_timeline_overrides_drifting_provider_labels(self):
        segments = [{"start": 1, "end": 2, "text": "甲", "speaker": "S1", "provider_speaker": "S1"},
                    {"start": 11, "end": 12, "text": "甲", "speaker": "S2", "provider_speaker": "S2"}]
        turns = [{"start": 0, "end": 3, "speaker": "S1"}, {"start": 10, "end": 13, "speaker": "S1"}]
        result = assign_speakers(segments, turns)
        self.assertEqual([s["speaker"] for s in result], ["S1", "S1"])
        self.assertEqual(result[1]["provider_speaker"], "S2")
        self.assertEqual(segments[1]["speaker"], "S2")

    def test_overlap_and_mixed_speaker_sentence_are_ambiguous(self):
        segments = [{"start": 0, "end": 2, "text": "混合语音", "speaker": "S1"}]
        turns = [{"start": 0, "end": 2, "speaker": "S1"}, {"start": 1, "end": 2, "speaker": "S2"}]
        result = assign_speakers(segments, turns)
        self.assertNotIn("speaker", result[0])
        self.assertEqual(result[0]["speaker_status"], "ambiguous")

    def test_subsecond_interjection_uses_unambiguous_global_turn(self):
        result = assign_speakers([{ "start": 1, "end": 1.2, "text": "嗯", "speaker": "S1"}],
                                  [{ "start": 0, "end": 2, "speaker": "S2"}])
        self.assertEqual(result[0]["speaker"], "S2")
        self.assertEqual(result[0]["speaker_status"], "assigned")

    def test_subsecond_overlapping_voices_remain_ambiguous(self):
        result = assign_speakers([{"start": 1, "end": 1.2, "text": "嗯"}],
                                  [{"start": 0, "end": 2, "speaker": "S1"},
                                   {"start": 1, "end": 2, "speaker": "S2"}])
        self.assertNotIn("speaker", result[0])
        self.assertEqual(result[0]["speaker_status"], "ambiguous")

    def test_failed_model_download_keeps_existing_models(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            model = root / "models/diarization/segmentation.onnx"
            model.parent.mkdir(parents=True)
            model.write_bytes(b"existing")
            with self.assertRaises(ValueError):
                install_models(root, opener=lambda *a, **k: io.BytesIO(b"corrupted"))
            self.assertEqual(model.read_bytes(), b"existing")
            self.assertFalse(any(model.parent.glob(".diarization-*")))


if __name__ == "__main__":
    unittest.main()

from __future__ import annotations

import array
import io
import json
import shutil
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

from plugscribe.chunking import (
    SilenceGap, detect_pcm_silences, parse_silencedetect, plan_speech_chunks, prepare_audio_chunks,
)
from plugscribe.config import Config
from plugscribe.credentials import MemoryCredentialStore
from plugscribe.transcription import MiniMaxTranscriber, Segment, Transcript, TranscriptionError, build_transcriber


class SilenceBudgetTests(unittest.TestCase):
    def test_minimax_no_speaker_chunk_continues_and_is_cached(self):
        chunks = [self.audio('noise.wav', [(1, 1000)]), self.audio('speech.wav', [(2, 2000)])]
        adapter = MiniMaxTranscriber(None, 'ffmpeg', cache_dir=self.root / 'cache',
                                    credential_store=MemoryCredentialStore({'minimax': 'fake-key'}))
        failure = HTTPError(adapter.endpoint, 422, 'unprocessable', {}, io.BytesIO(json.dumps({
            'error': {'type': 'unprocessable_entity_error',
                      'message': 'No clear speaker was detected. Please check the audio and try again. (711)'}
        }).encode()))
        response = unittest.mock.MagicMock()
        response.__enter__.return_value.read.return_value = b'{"text":"hello","segments":[{"start":0,"end":2,"text":"hello"}]}'
        with patch.object(adapter, '_split_audio', return_value=list(zip(chunks, [3363.2, 3396.7]))), \
             patch('plugscribe.transcription.urlopen', side_effect=[failure, response]) as request:
            options = dict(task_id='task', content_hash='hash', source_filename='source.wav')
            result = adapter.transcribe(chunks[0], **options)
            self.assertEqual(result['segments'][0]['start'], 3396.7)
            self.assertEqual(request.call_count, 2)
            adapter.transcribe(chunks[0], **options)
            self.assertEqual(request.call_count, 2)

    def test_other_422_errors_remain_failures_with_message(self):
        chunk = self.audio('invalid.wav', [(1, 1000)])
        adapter = MiniMaxTranscriber(None, 'ffmpeg')
        failure = HTTPError(adapter.endpoint, 422, 'unprocessable', {}, io.BytesIO(json.dumps({
            'error': {'type': 'unprocessable_entity_error', 'message': 'Invalid audio format (712)'}
        }).encode()))
        with patch('plugscribe.transcription.urlopen', side_effect=failure):
            with self.assertRaisesRegex(TranscriptionError, 'Invalid audio format'):
                adapter._request_chunk(chunk, 'fake-key')

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)

    def tearDown(self):
        self.temporary.cleanup()

    def audio(self, name, spans):
        path = self.root / name
        with wave.open(str(path), 'wb') as output:
            output.setparams((1, 2, 16000, 0, 'NONE', 'not compressed'))
            for seconds, amplitude in spans:
                samples = array.array('h', [amplitude] * int(seconds * 16000))
                if sys.byteorder != 'little':
                    samples.byteswap()
                output.writeframes(samples.tobytes())
        return path

    def test_long_silence_is_skipped_even_with_fixed_boundaries(self):
        chunks = plan_speech_chunks(14400, [SilenceGap(10, 14390)], target_seconds=240,
                                    overlap_seconds=8, silence_boundaries=False)
        self.assertEqual([(c.start, c.end) for c in chunks], [(0, 10.3), (14389.7, 14400)])
        self.assertEqual(plan_speech_chunks(14400, [SilenceGap(0, 14400)],
                                          target_seconds=240, overlap_seconds=8), [])

    def test_short_pauses_and_quiet_speech_are_retained_and_opt_out_works(self):
        gaps = [SilenceGap(10, 12), SilenceGap(20, 40)]
        chunks = plan_speech_chunks(50, gaps, target_seconds=240, overlap_seconds=8)
        self.assertEqual([(c.start, c.end) for c in chunks], [(0, 20.3), (39.7, 50)])
        full = plan_speech_chunks(50, gaps, target_seconds=240, overlap_seconds=8, skip_silence=False)
        self.assertEqual([(c.start, c.end) for c in full], [(0, 50)])

    def test_open_ended_silence_is_closed_at_recording_end(self):
        self.assertEqual(parse_silencedetect('silence_start: 12.3', 100), [SilenceGap(12.3, 100)])

    @unittest.skipUnless(shutil.which('ffmpeg'), 'FFmpeg unavailable')
    def test_real_pcm_fallback_leading_internal_trailing_silence(self):
        source = self.audio('mixed.wav', [(6, 0), (1, 200), (10, 0), (1, 200), (6, 0)])
        # 200/32768 is quiet speech (~ -44 dB), above the conservative skip threshold.
        gaps = detect_pcm_silences(source, shutil.which('ffmpeg'), threshold_db=-50, minimum_duration=.45)
        self.assertEqual(gaps, [SilenceGap(0, 6), SilenceGap(7, 17), SilenceGap(18, 24)])
        chunks, stats = prepare_audio_chunks(source, self.root, shutil.which('ffmpeg'), chunking='fixed', silence_skip_threshold_db=-50)
        self.assertEqual([offset for _, offset in chunks], [5.7, 16.7])
        self.assertAlmostEqual(stats['skipped_silence_seconds'], 20.8, places=2)
        self.assertLess(stats['planned_audio_seconds'], 4)

    def config(self, provider):
        return Config.from_dict(dict(source_dir=str(self.root), output_dir=str(self.root / 'out'),
                                     app_data_dir=str(self.root / 'data'), transcription_provider=provider))

    def test_all_provider_factories_share_options_and_legacy_defaults(self):
        for provider in ['local', 'minimax', 'stt-hub']:
            if sys.platform == 'win32' and provider == 'local':
                continue
            config = self.config(provider)
            adapter = build_transcriber(config)
            self.assertTrue(adapter.audio_options['skip_silence'])
            self.assertEqual(adapter.audio_options['silence_skip_threshold_db'], -35)
            values = config.to_dict()
            values['skip_silence'] = False
            self.assertFalse(build_transcriber(Config.from_dict(values)).audio_options['skip_silence'])

    def test_english_transcription_language_is_forwarded_to_providers(self):
        for provider in ['local', 'minimax', 'stt-hub']:
            if sys.platform == 'win32' and provider == 'local':
                continue
            config = Config.from_dict(dict(
                source_dir=str(self.root),
                output_dir=str(self.root / 'out'),
                app_data_dir=str(self.root / 'data'),
                transcription_provider=provider,
                language='en',
            ))
            self.assertEqual(build_transcriber(config).language, 'en')

    def test_minimax_sends_english_language_field_and_header(self):
        chunk = self.audio('english.wav', [(1, 1000)])
        adapter = MiniMaxTranscriber(None, 'ffmpeg', language='en')
        response = unittest.mock.MagicMock()
        response.__enter__.return_value.read.return_value = b'{"text":"hello","segments":[{"start":0,"end":1,"text":"hello"}]}'
        with patch('plugscribe.transcription.urlopen', return_value=response) as request:
            adapter._request_chunk(chunk, 'fake-key')
        sent = request.call_args.args[0]
        self.assertIn(b'name="language"\r\n\r\nen\r\n', sent.data)
        self.assertEqual(sent.headers['Language'], 'en')

    def test_silent_remote_audio_never_reads_key_or_sends_request(self):
        adapter = MiniMaxTranscriber(None, 'ffmpeg')
        with patch.object(adapter, '_split_audio', return_value=[]), \
             patch.object(adapter, '_api_key') as key, patch.object(adapter, '_request_chunk') as request:
            result = adapter.transcribe(self.root / 'silence.wav', task_id='task', content_hash='hash', source_filename='silence.wav')
        key.assert_not_called()
        request.assert_not_called()
        self.assertEqual(result['segments'], [])
        self.assertEqual(result['processing']['requested_chunks'], 0)

    def test_local_uses_shared_windows_and_preserves_original_offsets(self):
        if sys.platform == 'win32':
            self.skipTest('Local provider unavailable on Windows')
        adapter = build_transcriber(self.config('local'))
        with patch('plugscribe.transcription.prepare_audio_chunks', return_value=(
                [(self.root / 'chunk.wav', 500.0)], {'skipped_silence_seconds': 500})), \
             patch.object(adapter, '_transcribe_chunk', return_value=Transcript(
                 'hello', (Segment(1, 2, 'hello'),), 'zh', 'whisper.cpp', 'test')):
            result = adapter.transcribe(self.root / 'audio.wav', task_id='task', content_hash='hash', source_filename='audio.wav')
        self.assertEqual(result['segments'][0]['start'], 501)

    def test_retry_reuses_successful_chunks_and_invalidates_changed_model_or_audio(self):
        chunks = [self.audio('one.wav', [(1, 1000)]), self.audio('two.wav', [(1, 2000)])]
        options = dict(task_id='task', content_hash='hash', source_filename='source.wav')
        adapter = MiniMaxTranscriber(None, 'ffmpeg', cache_dir=self.root / 'cache',
                                    credential_store=MemoryCredentialStore({'minimax': 'fake-key'}))
        response = {'segments': [{'start': 0, 'end': 1, 'text': 'hello', 'speaker': 'S1'}]}
        with patch.object(adapter, '_split_audio', return_value=list(zip(chunks, [0, 500]))), \
             patch.object(adapter, '_request_chunk', side_effect=[response, RuntimeError('network failure')]) as request:
            with self.assertRaisesRegex(RuntimeError, 'network failure'):
                adapter.transcribe(chunks[0], **options)
            self.assertEqual(request.call_count, 2)
        # A new adapter simulates restarting the installed app.
        adapter = MiniMaxTranscriber(None, 'ffmpeg', cache_dir=self.root / 'cache',
                                    credential_store=MemoryCredentialStore({'minimax': 'fake-key'}))
        with patch.object(adapter, '_split_audio', return_value=list(zip(chunks, [0, 500]))), \
             patch.object(adapter, '_request_chunk', return_value=response) as request:
            result = adapter.transcribe(chunks[0], **options)
            self.assertEqual(request.call_count, 1)
            self.assertEqual(result['processing']['cached_chunks'], 1)
            self.assertEqual(result['segments'][-1]['start'], 500)
            adapter.transcribe(chunks[0], **options)
            self.assertEqual(request.call_count, 1)
            adapter.model = 'another-model'
            adapter.transcribe(chunks[0], **options)
            self.assertEqual(request.call_count, 3)
            chunks[0].write_bytes(b'changed audio')
            adapter.transcribe(chunks[0], **options)
            self.assertEqual(request.call_count, 4)
            adapter.start_new_attempt('task')
            adapter.transcribe(chunks[0], **options)
            self.assertEqual(request.call_count, 6)
            adapter.transcribe(chunks[0], **options)
            self.assertEqual(request.call_count, 6)

    def test_provider_cache_isolation_and_stt_hub_resume(self):
        chunk = self.audio('shared.wav', [(1, 1000)])
        official = MiniMaxTranscriber(None, 'ffmpeg', cache_dir=self.root / 'cache')
        hub = MiniMaxTranscriber(None, 'ffmpeg', cache_dir=self.root / 'cache',
                                endpoint_profile='stt-hub', endpoint='http://localhost:8188/v1/speech_to_text',
                                credential_store=MemoryCredentialStore({'stt-hub': 'fake-token'}))
        self.assertNotEqual(official._chunk_cache_path(chunk, 0), hub._chunk_cache_path(chunk, 0))
        with patch.object(hub, '_split_audio', return_value=[(chunk, 100)]), \
             patch.object(hub, '_request_chunk', return_value={'text': 'hub result'}) as request:
            options = dict(task_id='hub-task', content_hash='hash', source_filename='shared.wav')
            hub.transcribe(chunk, **options)
            result = hub.transcribe(chunk, **options)
        request.assert_called_once()
        self.assertEqual(result['processing']['cached_chunks'], 1)
        self.assertEqual(result['processing']['requested_chunks'], 0)

    def test_corrupt_cache_is_not_used(self):
        chunk = self.audio('one.wav', [(1, 1000)])
        adapter = MiniMaxTranscriber(None, 'ffmpeg', cache_dir=self.root / 'cache',
                                    credential_store=MemoryCredentialStore({'minimax': 'fake-key'}))
        cache = adapter._chunk_cache_path(chunk, 0)
        cache.parent.mkdir()
        cache.write_text(json.dumps({'payload': {}, 'payload_hash': 'wrong'}))
        with patch.object(adapter, '_split_audio', return_value=[(chunk, 0)]), \
             patch.object(adapter, '_request_chunk', return_value={'text': ''}) as request:
            adapter.transcribe(chunk, task_id='task', content_hash='hash', source_filename='one.wav')
        request.assert_called_once()


if __name__ == '__main__':
    unittest.main()

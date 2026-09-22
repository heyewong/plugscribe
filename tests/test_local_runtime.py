from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from plugscribe.local_runtime import MODEL_MIRROR_URL, MODEL_SHA1, MODEL_DOWNLOAD_URL, install_model


class LocalRuntimeTests(unittest.TestCase):
    def test_failed_checksum_never_leaves_partial_model(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "ggml-base.bin"

            class Response:
                def __init__(self): self.used = False
                def __enter__(self): return self
                def __exit__(self, *_): return False
                def read(self, *_):
                    if self.used: return b""
                    self.used = True
                    return b"bad"

            with self.assertRaisesRegex(ValueError, "校验失败"):
                install_model(target, opener=lambda *_args, **_kwargs: Response())
            self.assertFalse(target.exists())
            self.assertFalse(list(target.parent.glob("*.part")))

    def test_manifest_is_pinned(self):
        self.assertEqual(len(MODEL_SHA1), 40)

    def test_official_source_failure_uses_pinned_mirror(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "ggml-base.bin"
            calls = []

            class Response:
                def __enter__(self): return self
                def __exit__(self, *_): return False
                def read(self, *_): return b""

            def opener(url, **_kwargs):
                calls.append(url)
                if url == MODEL_DOWNLOAD_URL:
                    raise OSError("official source unavailable")
                return Response()

            with self.assertRaisesRegex(ValueError, "校验失败"):
                install_model(target, opener=opener)
            self.assertEqual(calls, [MODEL_DOWNLOAD_URL, MODEL_MIRROR_URL])


if __name__ == "__main__":
    unittest.main()

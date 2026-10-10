import json
import plistlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from plugscribe.app import release_version


class ReleaseVersionTests(unittest.TestCase):
    def test_macos_uses_full_beta_label(self):
        with tempfile.TemporaryDirectory() as directory:
            contents = Path(directory) / 'Contents'
            package = contents / 'Resources/app/plugscribe'
            package.mkdir(parents=True)
            with (contents / 'Info.plist').open('wb') as handle:
                plistlib.dump({'PlugScribeReleaseVersion': '0.1.0-beta.4'}, handle)
            with patch('plugscribe.app.__file__', str(package / 'app.pyc')):
                self.assertEqual(release_version(), '0.1.0-beta.4')

    def test_windows_reads_bom_metadata(self):
        with tempfile.TemporaryDirectory() as directory:
            package = Path(directory) / 'backend/_internal/plugscribe'
            package.mkdir(parents=True)
            (package / 'release.json').write_text(json.dumps({'version': '0.1.0-beta.4'}), encoding='utf-8-sig')
            with patch('plugscribe.app.__file__', str(package / 'app.pyc')):
                self.assertEqual(release_version(), '0.1.0-beta.4')

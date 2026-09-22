"""First-run UI contract for provider credentials."""

import unittest

from plugscribe.ui import SETUP_PAGE


class FirstRunCredentialUiTests(unittest.TestCase):
    def test_minimax_key_is_direct_entry_and_not_a_file_picker(self):
        self.assertIn('id="minimax_api_key" type="password"', SETUP_PAGE)
        self.assertIn('label>MiniMax API Key</label>', SETUP_PAGE)
        self.assertNotIn('data-choose="minimax_api_key_file"', SETUP_PAGE)
        self.assertNotIn("'minimax_api_key',", SETUP_PAGE)

    def test_keychain_save_failure_blocks_setup_save(self):
        self.assertIn("/api/settings/minimax-credentials", SETUP_PAGE)
        self.assertIn("if(!kr.ok||!kd.accepted)throw Error", SETUP_PAGE)
        self.assertIn("label:'MiniMax API Key'", SETUP_PAGE)

    def test_local_model_has_first_run_install_action(self):
        self.assertIn('id="model_path" value="~/Models/ggml-base.bin"', SETUP_PAGE)
        self.assertIn('id="install-local-model"', SETUP_PAGE)
        self.assertIn("/api/local-runtime/install", SETUP_PAGE)


if __name__ == "__main__":
    unittest.main()

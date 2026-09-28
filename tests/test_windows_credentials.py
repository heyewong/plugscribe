import ctypes
import unittest
from unittest.mock import patch

from plugscribe import credentials


class FakeAPI:
    def __init__(self):
        self.values = {}
        self.records = []
        self.user_names = {}

    def CredWriteW(self, record, flags):
        r = record._obj
        self.values[r.TargetName] = ctypes.string_at(r.CredentialBlob, r.CredentialBlobSize)
        self.user_names[r.TargetName] = r.UserName
        return 1

    def CredReadW(self, target, kind, flags, out):
        raw = self.values.get(target)
        if raw is None:
            return 0
        blob = (ctypes.c_ubyte * len(raw)).from_buffer_copy(raw)
        record = credentials._CREDENTIALW(Type=kind, TargetName=target,
            CredentialBlobSize=len(raw), CredentialBlob=blob)
        self.records.append((record, blob))
        ctypes.cast(out, ctypes.POINTER(ctypes.POINTER(credentials._CREDENTIALW)))[0] = ctypes.pointer(record)
        return 1

    def CredDeleteW(self, target, kind, flags):
        self.values.pop(target, None)
        return 1

    def CredFree(self, pointer):
        return None


class WindowsCredentialStoreTests(unittest.TestCase):
    def make_store(self):
        api = FakeAPI()
        with patch.object(credentials.os, "name", "nt"):
            store = credentials.WindowsCredentialStore(api=api)
        return store, api

    def test_round_trip_and_delete(self):
        store, api = self.make_store()
        store.set("demo", "密钥-token")
        self.assertEqual(store.get("demo"), "密钥-token")
        self.assertIn("com.plugscribe.credentials/demo", api.values)
        self.assertEqual(api.user_names["com.plugscribe.credentials/demo"], "PlugScribe")
        store.delete("demo")
        self.assertIsNone(store.get("demo"))

    def test_missing_and_empty_values(self):
        store, _ = self.make_store()
        self.assertIsNone(store.get("missing"))
        with self.assertRaises(ValueError):
            store.set("empty", "")
        with self.assertRaises(ValueError):
            store.set("nul", "a\x00b")

    def test_constructor_is_windows_only(self):
        with patch.object(credentials.os, "name", "posix"):
            with self.assertRaises(OSError):
                credentials.WindowsCredentialStore(api=FakeAPI())

    def test_oversized_value_is_rejected(self):
        store, _ = self.make_store()
        with self.assertRaises(ValueError):
            store.set("large", "x" * 1281)  # 2562 UTF-16LE bytes

    def test_default_store(self):
        # ``default_credential_store`` dispatches through the platform
        # adapter, not ``os.name``.  Patch the actual decision point so this
        # contract remains meaningful on a Windows CI runner too.
        with patch.object(credentials.platform_support, "is_windows", return_value=False):
            self.assertIsInstance(credentials.default_credential_store(), credentials.KeychainCredentialStore)

    def test_default_windows_store_uses_factory(self):
        with patch.object(credentials.platform_support, "is_windows", return_value=True), \
             patch.object(credentials, "WindowsCredentialStore") as factory:
            credentials.default_credential_store()
        factory.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()

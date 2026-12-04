"""SemVer 2.0 parsing and precedence."""

from __future__ import annotations

import unittest

from plugscribe import versioning


class ParseTests(unittest.TestCase):
    def test_accepts_valid_versions(self):
        for value in (
            "0.1.0",
            "v0.1.0",
            "1.2.3-alpha",
            "1.2.3-alpha.1",
            "1.2.3-0.3.7",
            "1.2.3-x.7.z.92",
            "1.2.3+20130313144700",
            "1.2.3-beta+exp.sha.5114f85",
        ):
            with self.subTest(value=value):
                self.assertIsNotNone(versioning.parse(value))

    def test_rejects_invalid_versions(self):
        for value in ("", "v", "1", "1.2", "1.2.3.4", "01.2.3", "1.02.3", "1.2.03",
                      "1.2.3-", "1.2.3-beta.01", "1.2.3+", "1.2.3-beta..1"):
            with self.subTest(value=value):
                self.assertIsNone(versioning.parse(value))

    def test_normalize_preserves_semver_fields(self):
        self.assertEqual(versioning.normalize("v1.2.3-beta.2+sha.abc"), "1.2.3-beta.2+sha.abc")
        self.assertIsNone(versioning.normalize("1.2"))


class PrecedenceTests(unittest.TestCase):
    def test_specification_chain(self):
        chain = [
            "1.0.0-alpha",
            "1.0.0-alpha.1",
            "1.0.0-alpha.beta",
            "1.0.0-beta",
            "1.0.0-beta.2",
            "1.0.0-beta.11",
            "1.0.0-rc.1",
            "1.0.0",
        ]
        for left, right in zip(chain, chain[1:]):
            with self.subTest(left=left, right=right):
                self.assertEqual(versioning.compare(left, right), -1)

    def test_numeric_identifiers_compare_numerically(self):
        self.assertEqual(versioning.compare("1.0.0-beta.2", "1.0.0-beta.11"), -1)
        self.assertEqual(versioning.compare("1.0.0-beta.11", "1.0.0-beta.2"), 1)

    def test_build_metadata_is_ignored(self):
        self.assertEqual(versioning.compare("1.0.0+001", "1.0.0+exp.sha.5114f85"), 0)
        self.assertEqual(versioning.compare("1.0.0-rc.1+one", "1.0.0-rc.1+two"), 0)

    def test_invalid_comparison_returns_none(self):
        self.assertIsNone(versioning.compare("1.2", "1.2.3"))


if __name__ == "__main__":
    unittest.main()

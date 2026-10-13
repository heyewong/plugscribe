from __future__ import annotations

import unittest

from plugscribe import ed25519

# RFC 8032 section 7.1 test vectors (Ed25519).
VECTORS = [
    {
        "seed": "9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60",
        "public": "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a",
        "message": "",
        "signature": (
            "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e065224901555fb8821590a33bacc61e39701cf9b46b"
            "d25bf5f0595bbe24655141438e7a100b"
        ),
    },
    {
        "seed": "4ccd089b28ff96da9db6c346ec114e0f5b8a319f35aba624da8cf6ed4fb8a6fb",
        "public": "3d4017c3e843895a92b70aa74d1b7ebc9c982ccf2ec4968cc0cd55f12af4660c",
        "message": "72",
        "signature": (
            "92a009a9f0d4cab8720e820b5f642540a2b27b5416503f8fb3762223ebdb69da085ac1e43e15996e458f3613d0f11d8c"
            "387b2eaeb4302aeeb00d291612bb0c00"
        ),
    },
    {
        "seed": "c5aa8df43f9f837bedb7442f31dcb7b166d38535076f094b85ce3a2e0b4458f7",
        "public": "fc51cd8e6218a1a38da47ed00230f0580816ed13ba3303ac5deb911548908025",
        "message": "af82",
        "signature": (
            "6291d657deec24024827e69c3abe01a30ce548a284743a445e3680d7db5ac3ac18ff9b538d16f290ae67f760984dc659"
            "4a7c15e9716ed28dc027beceea1ec40a"
        ),
    },
]


class Ed25519VectorTests(unittest.TestCase):
    def test_rfc8032_vectors(self):
        for vector in VECTORS:
            seed = bytes.fromhex(vector["seed"])
            message = bytes.fromhex(vector["message"])
            self.assertEqual(ed25519.public_key(seed).hex(), vector["public"])
            self.assertEqual(ed25519.sign(message, seed).hex(), vector["signature"])
            self.assertTrue(ed25519.verify(bytes.fromhex(vector["signature"]), message, bytes.fromhex(vector["public"])))

    def test_round_trip_for_arbitrary_payloads(self):
        seed = bytes(range(32))
        public = ed25519.public_key(seed)
        for payload in (b"", b"plugscribe", b"\x00\xff" * 100):
            signature = ed25519.sign(payload, seed)
            self.assertTrue(ed25519.verify(signature, payload, public))

    def test_tampering_is_rejected(self):
        seed = bytes(range(32))
        public = ed25519.public_key(seed)
        signature = ed25519.sign(b"payload", seed)
        other = ed25519.public_key(bytes(reversed(range(32))))
        self.assertFalse(ed25519.verify(signature, b"payloaD", public))
        self.assertFalse(ed25519.verify(signature, b"payload", other))
        flipped = bytearray(signature)
        flipped[0] ^= 0x01
        self.assertFalse(ed25519.verify(bytes(flipped), b"payload", public))
        self.assertFalse(ed25519.verify(signature[:63], b"payload", public))
        self.assertFalse(ed25519.verify(signature, b"payload", public[:31]))
        # S must be reduced modulo L.
        overflow = signature[:32] + (ed25519._L).to_bytes(32, "little")
        self.assertFalse(ed25519.verify(overflow, b"payload", public))

    def test_bad_lengths_are_rejected(self):
        with self.assertRaises(ValueError):
            ed25519.public_key(b"short")
        with self.assertRaises(ValueError):
            ed25519.sign(b"payload", b"short")


if __name__ == "__main__":
    unittest.main()

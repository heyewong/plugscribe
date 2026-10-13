#!/usr/bin/env python3
"""Generate the release signing key and sign PlugScribe beta manifests.

The private key is a 32-byte Ed25519 seed kept as hex outside the repository
(mode 600); only the public key is embedded in the client
(``plugscribe/update_signing.py``). Commands:

    sign_manifest.py keygen --private-key <path>
    sign_manifest.py sign --private-key <path> --key-id <id> --manifest <path>
    sign_manifest.py verify --public-key <hex> --manifest <path>
"""

from __future__ import annotations

import argparse
import json
import os
import stat
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from plugscribe import ed25519  # noqa: E402
from plugscribe.update_signing import canonical_bytes, sign_manifest, verify_manifest  # noqa: E402


def _read_seed(path: Path) -> bytes:
    raw = path.read_text(encoding="utf-8").strip()
    seed = bytes.fromhex(raw)
    if len(seed) != 32:
        raise SystemExit("private key must be 64 hex characters (32 bytes)")
    return seed


def keygen(path: Path) -> int:
    if path.exists():
        print(f"refusing to overwrite existing private key: {path}", file=sys.stderr)
        return 1
    seed = os.urandom(32)
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(seed.hex() + "\n")
    path.chmod(stat.S_IRUSR | stat.S_IWUSR)
    print(json.dumps({"private_key": str(path), "public_key": ed25519.public_key(seed).hex()}, indent=2))
    return 0


def sign(path: Path, seed: bytes, key_id: str | None) -> int:
    manifest = json.loads(path.read_text(encoding="utf-8"))
    signed = sign_manifest(manifest, seed, key_id=key_id)
    path.write_text(json.dumps(signed, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"signed {path} (key_id={key_id!r}, canonical_bytes={len(canonical_bytes(signed))})")
    return 0


def verify(path: Path, public_key: str) -> int:
    manifest = json.loads(path.read_text(encoding="utf-8"))
    result = verify_manifest(manifest, {None: bytes.fromhex(public_key)})
    print(result)
    return 0 if result == "verified" else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    key = commands.add_parser("keygen", help="generate a new Ed25519 signing key")
    key.add_argument("--private-key", type=Path, required=True)

    signing = commands.add_parser("sign", help="sign a manifest in place")
    signing.add_argument("--private-key", type=Path, required=True)
    signing.add_argument("--key-id")
    signing.add_argument("--manifest", type=Path, required=True)

    checking = commands.add_parser("verify", help="verify a manifest against a public key")
    checking.add_argument("--public-key", required=True, help="hex public key")
    checking.add_argument("--manifest", type=Path, required=True)

    args = parser.parse_args(argv)
    if args.command == "keygen":
        return keygen(args.private_key)
    if args.command == "sign":
        return sign(args.manifest, _read_seed(args.private_key), args.key_id)
    return verify(args.manifest, args.public_key)


if __name__ == "__main__":
    raise SystemExit(main())

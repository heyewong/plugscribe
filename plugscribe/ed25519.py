"""Minimal RFC 8032 Ed25519 (pure Python, no third-party dependencies).

The desktop client must verify the update manifest signature without pulling a
crypto dependency into the packaged app, so this module vendors the classic
reference implementation. It is used for both signing (release tooling) and
verification (client). Correctness is pinned by the RFC 8032 test vectors in
``tests/test_ed25519.py``.
"""

from __future__ import annotations

import hashlib

_Q = 2 ** 255 - 19
_L = 2 ** 252 + 27742317777372353535851937790883648493
_D = -121665 * pow(121666, _Q - 2, _Q) % _Q
_I = pow(2, (_Q - 1) // 4, _Q)


def _hash(message: bytes) -> bytes:
    return hashlib.sha512(message).digest()


def _bits(value: bytes, index: int) -> int:
    return (value[index // 8] >> (index % 8)) & 1


def _modp_inv(value: int) -> int:
    return pow(value, _Q - 2, _Q)


def _sha512_modq(message: bytes) -> int:
    return int.from_bytes(_hash(message), "little") % _L


def _xrecover(y: int) -> int:
    xx = (y * y - 1) * _modp_inv(_D * y * y + 1)
    x = pow(xx, (_Q + 3) // 8, _Q)
    if (x * x - xx) % _Q != 0:
        x = (x * _I) % _Q
    if x % 2 != 0:
        x = _Q - x
    return x


_BY = 4 * _modp_inv(5) % _Q
_BX = _xrecover(_BY)
_B = (_BX % _Q, _BY % _Q, 1, (_BX * _BY) % _Q)
_IDENT = (0, 1, 1, 0)


def _edwards_add(p: tuple, q_: tuple) -> tuple:
    x1, y1, z1, t1 = p
    x2, y2, z2, t2 = q_
    a = (y1 - x1) * (y2 - x2) % _Q
    b = (y1 + x1) * (y2 + x2) % _Q
    c = t1 * 2 * _D * t2 % _Q
    dd = z1 * 2 * z2 % _Q
    e = b - a
    f = dd - c
    g = dd + c
    h = b + a
    return (e * f % _Q, g * h % _Q, f * g % _Q, e * h % _Q)


def _edwards_double(p: tuple) -> tuple:
    x1, y1, z1, _t1 = p
    a = x1 * x1 % _Q
    b = y1 * y1 % _Q
    c = 2 * z1 * z1 % _Q
    h = (a + b) % _Q
    e = (h - (x1 + y1) * (x1 + y1)) % _Q
    g = (a - b) % _Q
    f = (c + g) % _Q
    return (e * f % _Q, g * h % _Q, f * g % _Q, e * h % _Q)


def _scalarmult(p: tuple, e: int) -> tuple:
    result = _IDENT
    addend = p
    while e > 0:
        if e & 1:
            result = _edwards_add(result, addend)
        addend = _edwards_double(addend)
        e >>= 1
    return result


def _encodepoint(p: tuple) -> bytes:
    x, y, z, _t = p
    zi = _modp_inv(z)
    x = x * zi % _Q
    y = y * zi % _Q
    bits = [(y >> i) & 1 for i in range(255)] + [x & 1]
    return bytes(sum(bits[i * 8 + j] << j for j in range(8)) for i in range(32))


def _decodepoint(data: bytes) -> tuple:
    if len(data) != 32:
        raise ValueError("point must be 32 bytes")
    y = int.from_bytes(data, "little") & ((1 << 255) - 1)
    x = _xrecover(y)
    if x & 1 != (data[31] >> 7):
        x = _Q - x
    point = (x, y, 1, x * y % _Q)
    if (point[1] * point[1] - point[0] * point[0] - 1 - _D * point[0] * point[0] * point[1] * point[1]) % _Q != 0:
        raise ValueError("decoding point that is not on curve")
    return point


def _secret_scalar(seed: bytes) -> int:
    digest = _hash(seed)
    return 2 ** 254 + sum(2 ** i * _bits(digest, i) for i in range(3, 254))


def public_key(seed: bytes) -> bytes:
    """Return the 32-byte public key for a 32-byte private seed."""
    if len(seed) != 32:
        raise ValueError("private seed must be 32 bytes")
    return _encodepoint(_scalarmult(_B, _secret_scalar(seed)))


def sign(message: bytes, seed: bytes) -> bytes:
    """Return the 64-byte Ed25519 signature of ``message`` under ``seed``."""
    if len(seed) != 32:
        raise ValueError("private seed must be 32 bytes")
    digest = _hash(seed)
    a = _secret_scalar(seed)
    r = _sha512_modq(digest[32:] + message)
    encoded_r = _encodepoint(_scalarmult(_B, r))
    h = _sha512_modq(encoded_r + public_key(seed) + message)
    s = (r + h * a) % _L
    return encoded_r + s.to_bytes(32, "little")


def verify(signature: bytes, message: bytes, public: bytes) -> bool:
    """Return True when ``signature`` is valid for ``message`` under ``public``."""
    if len(signature) != 64 or len(public) != 32:
        return False
    try:
        r = _decodepoint(signature[:32])
        a = _decodepoint(public)
    except ValueError:
        return False
    s = int.from_bytes(signature[32:], "little")
    if s >= _L:
        return False
    h = _sha512_modq(signature[:32] + public + message)
    return _encodepoint(_scalarmult(_B, s)) == _encodepoint(_edwards_add(r, _scalarmult(a, h)))

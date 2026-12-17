"""secp256k1 ECDSA with Ethereum's digest and address conventions, pure Python.

Supports what x402 needs and nothing more:

* derive the Ethereum address of a private key,
* sign a 32-byte digest deterministically (RFC 6979) with a recoverable
  ``r || s || v`` signature,
* recover the signer of a digest from such a signature (used by the tests and
  by the oracle-verification skill).

This is deliberately not a general-purpose wallet: it never talks to a node,
never builds a transaction and never touches gas.
"""

from __future__ import annotations

import hashlib
import hmac

from .keccak import keccak_256

P = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEFFFFFC2F
N = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141
A = 0
B = 7
GX = 0x79BE667EF9DCBBAC55A06295CE870B07029BFCDB2DCE28D959F2815B16F81798
GY = 0x483ADA7726A3C4655DA4FBFC0E1108A8FD17B448A68554199C47D08FFB10D4B8
G = (GX, GY)

# A point is a tuple (x, y) with ints, or None for the point at infinity.


def _inv(value: int, modulus: int) -> int:
    return pow(value % modulus, -1, modulus)


def _point_add(p1, p2):
    if p1 is None:
        return p2
    if p2 is None:
        return p1
    x1, y1 = p1
    x2, y2 = p2
    if x1 == x2:
        if (y1 + y2) % P == 0:
            return None
        # doubling
        lam = (3 * x1 * x1 + A) * _inv(2 * y1, P) % P
    else:
        lam = (y2 - y1) * _inv(x2 - x1, P) % P
    x3 = (lam * lam - x1 - x2) % P
    y3 = (lam * (x1 - x3) - y1) % P
    return (x3, y3)


def _scalar_mult(k: int, point=G):
    if k % N == 0 or point is None:
        return None
    k %= N
    result = None
    addend = point
    while k:
        if k & 1:
            result = _point_add(result, addend)
        addend = _point_add(addend, addend)
        k >>= 1
    return result


def _int_from_bytes(value: bytes) -> int:
    return int.from_bytes(value, "big")


def _bytes_from_int(value: int, length: int = 32) -> bytes:
    return value.to_bytes(length, "big")


def private_key_to_public_key(private_key: int) -> bytes:
    """Uncompressed 64-byte public key (x || y, without the 0x04 prefix)."""
    point = _scalar_mult(private_key)
    if point is None:
        raise ValueError("invalid private key")
    return _bytes_from_int(point[0]) + _bytes_from_int(point[1])


def public_key_to_address(public_key: bytes) -> str:
    """EIP-55 checksummed address for a 64-byte uncompressed public key."""
    if len(public_key) == 65 and public_key[0] == 4:
        public_key = public_key[1:]
    if len(public_key) != 64:
        raise ValueError("public key must be 64 bytes (x || y)")
    raw = keccak_256(public_key)[-20:]
    return to_checksum_address("0x" + raw.hex())


def to_checksum_address(address: str) -> str:
    """Return ``address`` in EIP-55 mixed-case form."""
    lowered = address.lower()
    if lowered.startswith("0x"):
        lowered = lowered[2:]
    if len(lowered) != 40:
        raise ValueError("address must be 20 bytes")
    try:
        int(lowered, 16)
    except ValueError:
        raise ValueError("address is not hexadecimal")
    digest = keccak_256(lowered.encode("ascii")).hex()
    out = []
    for i, char in enumerate(lowered):
        if char in "0123456789":
            out.append(char)
        else:
            out.append(char.upper() if int(digest[i], 16) >= 8 else char)
    return "0x" + "".join(out)


def is_address(value: str) -> bool:
    if not isinstance(value, str):
        return False
    text = value[2:] if value.lower().startswith("0x") else value
    if len(text) != 40:
        return False
    try:
        int(text, 16)
    except ValueError:
        return False
    return True


def private_key_to_address(private_key: int) -> str:
    return public_key_to_address(private_key_to_public_key(private_key))


def parse_private_key(value: str) -> int:
    """Parse a 0x-prefixed (or bare) 32-byte hex private key."""
    if not isinstance(value, str):
        raise ValueError("private key must be a hex string")
    text = value.strip()
    if text.lower().startswith("0x"):
        text = text[2:]
    if len(text) != 64:
        raise ValueError("private key must be 32 bytes of hex (64 characters)")
    try:
        key = int(text, 16)
    except ValueError:
        raise ValueError("private key is not hexadecimal")
    if not 1 <= key < N:
        raise ValueError("private key is out of range for secp256k1")
    return key


def _rfc6979_nonces(private_key: int, digest: bytes):
    """Yield deterministic nonces from RFC 6979 (HMAC-SHA256)."""
    x = _bytes_from_int(private_key)
    h1 = _bytes_from_int(_int_from_bytes(digest) % N)
    v = b"\x01" * 32
    k = b"\x00" * 32
    k = hmac.new(k, v + b"\x00" + x + h1, hashlib.sha256).digest()
    v = hmac.new(k, v, hashlib.sha256).digest()
    k = hmac.new(k, v + b"\x01" + x + h1, hashlib.sha256).digest()
    v = hmac.new(k, v, hashlib.sha256).digest()
    while True:
        v = hmac.new(k, v, hashlib.sha256).digest()
        candidate = _int_from_bytes(v)
        if 1 <= candidate < N:
            yield candidate
        k = hmac.new(k, v + b"\x00", hashlib.sha256).digest()
        v = hmac.new(k, v, hashlib.sha256).digest()


def sign_digest(digest: bytes, private_key: int) -> bytes:
    """Sign a 32-byte digest, returning a 65-byte ``r || s || v`` signature.

    ``v`` is 27 or 28 (the EIP-712/EIP-191 convention, not the typed-transaction
    ``yParity`` 0/1). ``s`` is normalised to the lower half of the curve order.
    """
    if len(digest) != 32:
        raise ValueError("sign_digest expects a 32-byte digest")
    z = _int_from_bytes(digest)
    for nonce in _rfc6979_nonces(private_key, digest):
        point = _scalar_mult(nonce)
        if point is None:
            continue
        r = point[0] % N
        if r == 0:
            continue
        s = (_inv(nonce, N) * (z + r * private_key)) % N
        if s == 0:
            continue
        recovery_id = (point[1] & 1) | (2 if point[0] >= N else 0)
        if s > N // 2:
            s = N - s
            recovery_id ^= 1
        return _bytes_from_int(r) + _bytes_from_int(s) + bytes([27 + recovery_id])
    raise RuntimeError("could not produce a signature")


def recover_public_key(digest: bytes, signature: bytes) -> bytes:
    """Recover the 64-byte public key that produced ``signature`` over ``digest``."""
    if len(digest) != 32:
        raise ValueError("recover_public_key expects a 32-byte digest")
    if len(signature) != 65:
        raise ValueError("signature must be 65 bytes (r || s || v)")
    r = _int_from_bytes(signature[:32])
    s = _int_from_bytes(signature[32:64])
    v = signature[64]
    if v >= 27:
        v -= 27
    if v not in (0, 1, 2, 3):
        raise ValueError("unsupported recovery id")
    if not (1 <= r < N and 1 <= s < N):
        raise ValueError("signature values out of range")

    x = r + (v // 2) * N
    if x >= P:
        raise ValueError("signature does not recover to a curve point")
    alpha = (pow(x, 3, P) + A * x + B) % P
    beta = pow(alpha, (P + 1) // 4, P)
    if pow(beta, 2, P) != alpha:
        raise ValueError("signature does not recover to a curve point")
    y = beta if (beta & 1) == (v & 1) else P - beta

    z = _int_from_bytes(digest)
    r_inv = _inv(r, N)
    # Q = r^-1 (sR - zG)
    point = _point_add(
        _scalar_mult(s * r_inv % N, (x, y)),
        _scalar_mult((N - z % N) * r_inv % N, G),
    )
    if point is None:
        raise ValueError("signature recovers to the point at infinity")
    return _bytes_from_int(point[0]) + _bytes_from_int(point[1])


def recover_address(digest: bytes, signature: bytes) -> str:
    """Address that signed ``digest``, as an EIP-55 checksummed string."""
    return public_key_to_address(recover_public_key(digest, signature))


def verify_digest(digest: bytes, signature: bytes, address: str) -> bool:
    """True when ``signature`` over ``digest`` recovers to ``address``."""
    try:
        return recover_address(digest, signature).lower() == address.lower()
    except (ValueError, TypeError):
        return False

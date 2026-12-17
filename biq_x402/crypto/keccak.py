"""Keccak-256 (the original Keccak padding used by Ethereum), pure Python.

Only the standard library is used, so the whole client runs on a bare
``python3`` with no wheels to build. Speed is not the goal: one call hashes a
few hundred bytes at most.
"""

from __future__ import annotations

_MASK = 0xFFFFFFFFFFFFFFFF
_RATE = 136  # bytes, for a 256-bit output

_RC = (
    0x0000000000000001, 0x0000000000008082, 0x800000000000808A, 0x8000000080008000,
    0x000000000000808B, 0x0000000080000001, 0x8000000080008081, 0x8000000000008009,
    0x000000000000008A, 0x0000000000000088, 0x0000000080008009, 0x000000008000000A,
    0x000000008000808B, 0x800000000000008B, 0x8000000000008089, 0x8000000000008003,
    0x8000000000008002, 0x8000000000000080, 0x000000000000800A, 0x800000008000000A,
    0x8000000080008081, 0x8000000000008080, 0x0000000080000001, 0x8000000080008008,
)

# Rotation offsets indexed [x][y].
_ROT = (
    (0, 36, 3, 41, 18),
    (1, 44, 10, 45, 2),
    (62, 6, 43, 15, 61),
    (28, 55, 25, 21, 56),
    (27, 20, 39, 8, 14),
)


def _rol(value: int, shift: int) -> int:
    shift %= 64
    if shift == 0:
        return value & _MASK
    return ((value << shift) | (value >> (64 - shift))) & _MASK


def _keccak_f1600(state: list) -> None:
    for rnd in range(24):
        # theta
        c = [state[x] ^ state[x + 5] ^ state[x + 10] ^ state[x + 15] ^ state[x + 20] for x in range(5)]
        d = [c[(x - 1) % 5] ^ _rol(c[(x + 1) % 5], 1) for x in range(5)]
        for x in range(5):
            for y in range(5):
                state[x + 5 * y] ^= d[x]
        # rho + pi
        b = [0] * 25
        for x in range(5):
            for y in range(5):
                b[y + 5 * ((2 * x + 3 * y) % 5)] = _rol(state[x + 5 * y], _ROT[x][y])
        # chi
        for x in range(5):
            for y in range(5):
                state[x + 5 * y] = b[x + 5 * y] ^ ((~b[(x + 1) % 5 + 5 * y]) & b[(x + 2) % 5 + 5 * y] & _MASK)
        # iota
        state[0] ^= _RC[rnd]


def keccak_256(data: bytes) -> bytes:
    """Return the 32-byte Keccak-256 digest of ``data``."""
    if not isinstance(data, (bytes, bytearray, memoryview)):
        raise TypeError("keccak_256 expects bytes")
    msg = bytearray(data)
    # pad10*1 with the Keccak (pre-SHA3) domain byte 0x01
    msg.append(0x01)
    while len(msg) % _RATE != 0:
        msg.append(0x00)
    msg[-1] ^= 0x80

    state = [0] * 25
    for offset in range(0, len(msg), _RATE):
        block = msg[offset:offset + _RATE]
        for i in range(_RATE // 8):
            state[i] ^= int.from_bytes(block[i * 8:(i + 1) * 8], "little")
        _keccak_f1600(state)

    out = bytearray()
    while len(out) < 32:
        for i in range(_RATE // 8):
            out.extend(state[i].to_bytes(8, "little"))
        if len(out) < 32:
            _keccak_f1600(state)
    return bytes(out[:32])


def keccak_256_hex(value) -> str:
    """Keccak-256 of ``value`` as a ``0x``-prefixed hex string.

    A ``str`` is encoded as UTF-8, which is what the EIP-712 type strings and
    the ``name``/``version`` domain fields need.
    """
    if isinstance(value, str):
        value = value.encode("utf-8")
    return "0x" + keccak_256(value).hex()

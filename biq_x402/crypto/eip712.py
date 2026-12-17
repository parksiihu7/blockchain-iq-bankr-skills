"""EIP-712 typed-data hashing and EIP-3009 ``transferWithAuthorization``.

The x402 ``exact`` scheme on EVM signs an EIP-3009 authorization with EIP-712.
This module builds the same digest a USDC contract (and the x402 facilitator)
builds, so the signature is verifiable both on and off chain:

    domain     = { name, version, chainId, verifyingContract = USDC }
    type       = TransferWithAuthorization(address from,address to,uint256 value,
                                           uint256 validAfter,uint256 validBefore,
                                           bytes32 nonce)
    digest     = keccak256(0x1901 || domainSeparator || structHash)
"""

from __future__ import annotations

import secrets
from typing import Dict, List, Sequence, Tuple

from .keccak import keccak_256
from . import secp256k1

DOMAIN_TYPE_NAME = "EIP712Domain"
DOMAIN_TYPE_FIELDS = [
    ("name", "string"),
    ("version", "string"),
    ("chainId", "uint256"),
    ("verifyingContract", "address"),
]

TRANSFER_WITH_AUTHORIZATION = "TransferWithAuthorization"
TRANSFER_WITH_AUTHORIZATION_FIELDS = [
    ("from", "address"),
    ("to", "address"),
    ("value", "uint256"),
    ("validAfter", "uint256"),
    ("validBefore", "uint256"),
    ("nonce", "bytes32"),
]

# Common USDC domain values per CAIP-2 network. The server's PAYMENT-REQUIRED
# `extra.name` / `extra.version` always win; these are the fallbacks used when a
# challenge omits them, which the spec says clients should not have to guess.
KNOWN_USDC = {
    "eip155:8453": {
        "chain_id": 8453,
        "asset": "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913",
        "name": "USD Coin",
        "version": "2",
    },
    "eip155:137": {
        "chain_id": 137,
        "asset": "0x3c499c542cEF5E3811e1192ce70d8cC03d5c3359",
        "name": "USD Coin",
        "version": "2",
    },
    "eip155:84532": {
        "chain_id": 84532,
        "asset": "0x036CbD53842c5426634e7929541eC2318f3dCF7e",
        "name": "USDC",
        "version": "2",
    },
}


def encode_type(name: str, fields: Sequence[Tuple[str, str]]) -> str:
    return f"{name}(" + ",".join(f"{kind} {field}" for field, kind in fields) + ")"


def type_hash(name: str, fields: Sequence[Tuple[str, str]]) -> bytes:
    return keccak_256(encode_type(name, fields).encode("ascii"))


def _encode_value(kind: str, value) -> bytes:
    if kind == "string":
        return keccak_256(str(value).encode("utf-8"))
    if kind == "bytes":
        return keccak_256(bytes(value))
    if kind == "bool":
        return (1 if value else 0).to_bytes(32, "big")
    if kind == "address":
        if not secp256k1.is_address(str(value)):
            raise ValueError(f"invalid address: {value!r}")
        return bytes(12) + bytes.fromhex(str(value)[2:] if str(value).lower().startswith("0x") else str(value))
    if kind == "bytes32":
        raw = bytes.fromhex(str(value)[2:] if str(value).lower().startswith("0x") else str(value))
        if len(raw) != 32:
            raise ValueError("bytes32 value must be 32 bytes")
        return raw
    if kind.startswith("uint") or kind.startswith("int"):
        number = int(value)
        if number < 0:
            raise ValueError("negative integers are not supported here")
        return number.to_bytes(32, "big")
    raise ValueError(f"unsupported EIP-712 type: {kind}")


def hash_struct(name: str, fields: Sequence[Tuple[str, str]], values: Dict[str, object]) -> bytes:
    parts: List[bytes] = [type_hash(name, fields)]
    for field, kind in fields:
        if field not in values:
            raise ValueError(f"missing EIP-712 field: {field}")
        parts.append(_encode_value(kind, values[field]))
    return keccak_256(b"".join(parts))


def domain_separator(
    name: str,
    version: str,
    chain_id: int,
    verifying_contract: str,
) -> bytes:
    return hash_struct(
        DOMAIN_TYPE_NAME,
        DOMAIN_TYPE_FIELDS,
        {
            "name": name,
            "version": version,
            "chainId": chain_id,
            "verifyingContract": verifying_contract,
        },
    )


def transfer_with_authorization_digest(
    *,
    name: str,
    version: str,
    chain_id: int,
    verifying_contract: str,
    from_address: str,
    to_address: str,
    value: int,
    valid_after: int,
    valid_before: int,
    nonce: str,
) -> bytes:
    """EIP-712 digest of a USDC ``TransferWithAuthorization`` authorization."""
    separator = domain_separator(name, version, chain_id, verifying_contract)
    struct = hash_struct(
        TRANSFER_WITH_AUTHORIZATION,
        TRANSFER_WITH_AUTHORIZATION_FIELDS,
        {
            "from": from_address,
            "to": to_address,
            "value": value,
            "validAfter": valid_after,
            "validBefore": valid_before,
            "nonce": nonce,
        },
    )
    return keccak_256(b"\x19\x01" + separator + struct)


def new_nonce() -> str:
    """A 32-byte random nonce for EIP-3009 (uniqueness is what matters)."""
    return "0x" + secrets.token_bytes(32).hex()


def sign_transfer_authorization(
    *,
    private_key: int,
    name: str,
    version: str,
    chain_id: int,
    verifying_contract: str,
    from_address: str,
    to_address: str,
    value: int,
    valid_after: int,
    valid_before: int,
    nonce: str,
) -> Tuple[str, bytes]:
    """Return ``(0x-signature, digest)`` for a transfer authorization."""
    digest = transfer_with_authorization_digest(
        name=name,
        version=version,
        chain_id=chain_id,
        verifying_contract=verifying_contract,
        from_address=from_address,
        to_address=to_address,
        value=value,
        valid_after=valid_after,
        valid_before=valid_before,
        nonce=nonce,
    )
    signature = secp256k1.sign_digest(digest, private_key)
    return "0x" + signature.hex(), digest


def gwei_units(amount_atomic: str, decimals: int = 6) -> str:
    """Human-readable amount for logs, e.g. ``"10000"`` -> ``"0.01"``."""
    units = int(amount_atomic)
    whole, fraction = divmod(units, 10 ** decimals)
    if fraction == 0:
        return str(whole)
    return f"{whole}.{str(fraction).rjust(decimals, '0').rstrip('0')}"

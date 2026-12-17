"""Choosing a rail and building the ``PAYMENT-SIGNATURE`` payload.

Two steps, deliberately separate so both can be inspected before money moves:

1. ``select_requirement`` - pick the rail (Base by default), refuse an unknown
   token, refuse a price above the caller's ceiling.
2. ``build_payment`` - sign an EIP-3009 authorization for that rail, verify the
   signature recovers to our own address, and base64-encode the payload.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Dict, List, Optional, Sequence

from . import challenge as challenge_module
from .challenge import PaymentRequired, PaymentRequirement, b64encode_json
from .config import NETWORKS, USDC
from .crypto import eip712, secp256k1
from .errors import ChallengeParseError, PriceTooHigh, UnsupportedAsset, UnsupportedNetwork

# The authorization is backdated to absorb clock skew between us and the
# facilitator, and never valid for longer than the challenge allows.
CLOCK_SKEW_SECONDS = 600


@dataclass(frozen=True)
class PaymentPlan:
    requirement: PaymentRequirement
    payload: Dict[str, Any]
    header_value: str
    signature: str
    digest: str
    from_address: str
    to_address: str
    value_atomic: str
    valid_after: int
    valid_before: int
    nonce: str
    price_usd: Optional[Decimal]

    @property
    def price_text(self) -> str:
        return self.requirement.price_text

    def summary(self) -> Dict[str, Any]:
        return {
            "network": self.requirement.network,
            "network_label": self.requirement.network_label,
            "amount_atomic": self.value_atomic,
            "price": self.price_text,
            "asset": self.requirement.asset,
            "pay_to": self.to_address,
            "payer": self.from_address,
            "valid_after": self.valid_after,
            "valid_before": self.valid_before,
            "nonce": self.nonce,
            "digest": self.digest,
        }


def _chain_id(network: str) -> int:
    if not network.startswith("eip155:"):
        raise UnsupportedNetwork(network)
    try:
        return int(network.split(":", 1)[1])
    except ValueError:
        raise UnsupportedNetwork(network)


def select_requirement(
    required: PaymentRequired,
    *,
    network: str = "base",
    max_price_usd: Optional[float] = None,
    asset_allowlist: Optional[Sequence[str]] = None,
    prefer_cheapest: bool = False,
) -> PaymentRequirement:
    """Pick the payment rail to use, or explain why none is acceptable."""
    target = NETWORKS.get(network, network)
    evm_candidates: List[PaymentRequirement] = []
    wrong_scheme = []

    for requirement in required.accepts:
        if requirement.scheme != "exact":
            wrong_scheme.append(requirement.scheme)
            continue
        evm_candidates.append(requirement)

    if not evm_candidates:
        raise ChallengeParseError(
            "the challenge offers no 'exact' scheme payment method",
            details={"schemes": wrong_scheme, "networks": required.networks()},
        )

    on_network = [r for r in evm_candidates if r.network == target]
    if not on_network:
        raise UnsupportedNetwork(network, offered=required.networks())

    allowed = asset_allowlist
    if allowed is None:
        allowed = [meta["address"] for meta in USDC.values()]
    allowed_lower = {address.lower() for address in allowed}
    payable = [r for r in on_network if r.asset.lower() in allowed_lower]
    if not payable:
        raise UnsupportedAsset(target, assets=[r.asset for r in on_network])

    priced = [r for r in payable if r.price_usd is not None]
    if max_price_usd is not None:
        limit = Decimal(str(max_price_usd))
        affordable = [r for r in payable if r.price_usd is not None and r.price_usd <= limit]
        if not affordable:
            cheapest = min((r for r in priced), key=lambda r: r.price_usd, default=payable[0])
            raise PriceTooHigh(
                price_usd=format(cheapest.price_usd.normalize(), "f") if cheapest.price_usd else "?",
                limit_usd=format(limit.normalize(), "f"),
            )
        payable = affordable

    if prefer_cheapest and priced:
        return min(payable, key=lambda r: (r.price_usd if r.price_usd is not None else Decimal("999")))
    return payable[0]


def build_payment(
    required: PaymentRequired,
    requirement: PaymentRequirement,
    *,
    private_key: int,
    now: Optional[int] = None,
    nonce: Optional[str] = None,
    verify: bool = True,
) -> PaymentPlan:
    """Sign an EIP-3009 authorization and encode the ``PAYMENT-SIGNATURE`` payload."""
    if requirement.scheme != "exact":
        raise ChallengeParseError(f"unsupported scheme {requirement.scheme!r}")
    chain_id = _chain_id(requirement.network)

    token = requirement.token
    name = str(requirement.extra.get("name") or (token or {}).get("name") or "USD Coin")
    version = str(requirement.extra.get("version") or (token or {}).get("version") or "2")

    from_address = secp256k1.private_key_to_address(private_key)
    issued_at = int(now if now is not None else time.time())
    valid_after = issued_at - CLOCK_SKEW_SECONDS
    lifetime = max(60, int(requirement.max_timeout_seconds or 300))
    valid_before = issued_at + lifetime
    nonce_value = nonce or eip712.new_nonce()

    signature, digest = eip712.sign_transfer_authorization(
        private_key=private_key,
        name=name,
        version=version,
        chain_id=chain_id,
        verifying_contract=requirement.asset,
        from_address=from_address,
        to_address=requirement.pay_to,
        value=int(requirement.amount),
        valid_after=valid_after,
        valid_before=valid_before,
        nonce=nonce_value,
    )

    if verify:
        recovered = secp256k1.recover_address(digest, bytes.fromhex(signature[2:]))
        if recovered.lower() != from_address.lower():
            raise ChallengeParseError(
                "the signed authorization does not recover to our own address; refusing to send it",
                details={"recovered": recovered, "expected": from_address},
            )

    payload: Dict[str, Any] = {
        "x402Version": 2,
        "resource": required.resource or {"url": "", "description": "", "mimeType": "application/json"},
        "accepted": requirement.to_accepted(),
        "payload": {
            "signature": signature,
            "authorization": {
                "from": from_address,
                "to": requirement.pay_to,
                "value": requirement.amount,
                "validAfter": str(valid_after),
                "validBefore": str(valid_before),
                "nonce": nonce_value,
            },
        },
    }

    return PaymentPlan(
        requirement=requirement,
        payload=payload,
        header_value=b64encode_json(payload),
        signature=signature,
        digest="0x" + digest.hex(),
        from_address=from_address,
        to_address=requirement.pay_to,
        value_atomic=requirement.amount,
        valid_after=valid_after,
        valid_before=valid_before,
        nonce=nonce_value,
        price_usd=requirement.price_usd,
    )


def decode_payment_header(value: str) -> Dict[str, Any]:
    """Inverse of the payload encoding, used by ``biq inspect-payload`` and the tests."""
    import json

    return json.loads(challenge_module.b64decode_loose(value).decode("utf-8"))


def describe_rails(required: PaymentRequired) -> List[Dict[str, Any]]:
    """Human/agent-readable table of the rails on offer."""
    rows = []
    for requirement in required.accepts:
        rows.append(
            {
                "network": requirement.network,
                "network_label": requirement.network_label,
                "scheme": requirement.scheme,
                "price": requirement.price_text,
                "amount_atomic": requirement.amount,
                "asset": requirement.asset,
                "asset_symbol": requirement.symbol,
                "pay_to": requirement.pay_to,
                "max_timeout_seconds": requirement.max_timeout_seconds,
                "signable": requirement.network in NETWORKS.values() and requirement.token is not None,
            }
        )
    return rows

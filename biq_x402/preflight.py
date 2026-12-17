"""Zero-cost preflight: prove the whole x402 handshake without spending a cent.

A signed x402 payment carries a single-use EIP-3009 authorization, and the
server checks the signature before it can settle anything. So this command
builds a real ``PAYMENT-SIGNATURE`` for the live challenge with a throwaway
key that holds no USDC, sends it once, and reads the refusal:

* a refusal for *funds* means the server decoded the payload, checked the
  signature and agreed with the amount - everything a funded key would need;
* a refusal for *signature or schema* means the payload itself is wrong.

Nothing can be charged: the throwaway key holds no balance, and it is generated
in this process and never printed. That is what makes this safe to run as a
smoke test in CI or before the first funded call.
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass, field
from typing import Any, Dict, Optional

from .challenge import parse_settlement, reason_from_402
from .client import BiqClient
from .crypto import secp256k1
from .errors import ChallengeParseError
from .payment import build_payment, select_requirement

FUNDS = ("insufficient_funds", "insufficient_balance", "insufficient_funds_for_payment", "balance",
         "insufficient", "not_enough_funds", "underfunded", "funds")
SIGNATURE = ("invalid_signature", "signature", "invalid_authorization", "malformed", "invalid_payload",
             "decode", "invalid_payment", "schema", "bad_request")
TIME = ("valid_before", "expired", "not_yet_valid", "valid_after", "timeout")
NETWORK = ("network", "scheme", "asset", "unsupported", "mismatch")
REPLAY = ("nonce", "replay", "already_used")


@dataclass
class PreflightReport:
    path: str
    url: str
    verdict: str
    note: str
    challenge_status: int = 0
    response_status: int = 0
    reason: str = ""
    price: str = ""
    network: str = ""
    ephemeral_payer: str = ""
    settlement: Optional[Dict[str, Any]] = None
    details: Dict[str, Any] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.verdict == "payload-accepted"

    def summary(self) -> Dict[str, Any]:
        return {
            "path": self.path,
            "verdict": self.verdict,
            "note": self.note,
            "price": self.price,
            "network": self.network,
            "challenge_status": self.challenge_status,
            "response_status": self.response_status,
            "reason": self.reason,
            "ephemeral_payer": self.ephemeral_payer,
            "settlement": self.settlement,
        }


def classify(reason: str) -> str:
    text = (reason or "").lower()
    for group, name in ((FUNDS, "funds"), (SIGNATURE, "signature"), (TIME, "time"),
                        (NETWORK, "network"), (REPLAY, "nonce")):
        if any(token in text for token in group):
            return name
    return "unknown"


def verify_payload(client: BiqClient, path: str, params: Optional[Dict[str, Any]] = None, *,
                   network: Optional[str] = None) -> PreflightReport:
    probe = client.probe(path, params)
    if probe.status == 200:
        return PreflightReport(
            path=path, url=probe.url, verdict="no-challenge", challenge_status=200,
            note="this resource answered without asking for payment; nothing to verify",
        )
    challenge = probe.challenge
    if challenge is None:  # pragma: no cover - probe raises instead
        raise ChallengeParseError(f"{path} did not return a challenge")
    requirement = select_requirement(challenge, network=network or client.settings.network,
                                    max_price_usd=None)

    throwaway = secrets.randbelow(secp256k1.N - 1) + 1
    plan = build_payment(challenge, requirement, private_key=throwaway)
    response = client.transport.get(probe.url, headers={"PAYMENT-SIGNATURE": plan.header_value})
    settlement = parse_settlement(response.headers)
    reason = reason_from_402(response.headers, response.json())

    if response.status == 200:
        # The server settled a payment from a key with no funds. It should be
        # impossible; say so loudly rather than hiding it.
        return PreflightReport(
            path=path, url=probe.url, verdict="settled-unexpectedly",
            note="the server answered 200 to an unfunded throwaway key — check the payer address "
                 "and the settlement report before trusting this endpoint",
            challenge_status=402, response_status=200, reason=reason,
            price=requirement.price_text, network=requirement.network,
            ephemeral_payer=plan.from_address, settlement=settlement,
        )

    category = classify(reason)
    verdict_map = {
        "funds": ("payload-accepted",
                  "the server decoded the payload, verified the signature and simulated the EIP-3009 "
                  "transfer; it stopped only because the throwaway wallet holds no USDC"),
        "nonce": ("payload-accepted",
                  "the server parsed the payload and rejected the nonce; signing and schema are fine"),
        "signature": ("rejected", "the server refused the payload itself (signature or schema)"),
        "time": ("clock", "the payload's validity window was refused — check the local clock"),
        "network": ("config", "the server refused the rail the payload named"),
        "unknown": ("inconclusive", "the refusal does not name a cause; read the reason and body"),
    }
    verdict, note = verdict_map[category]
    return PreflightReport(
        path=path, url=probe.url, verdict=verdict, note=note,
        challenge_status=402, response_status=response.status, reason=reason,
        price=requirement.price_text, network=requirement.network,
        ephemeral_payer=plan.from_address, settlement=settlement,
        details={"body": response.body_snippet(400)},
    )

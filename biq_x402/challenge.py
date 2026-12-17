"""Parsing the x402 v2 payment challenge (HTTP 402 + ``PAYMENT-REQUIRED``).

The header is base64-encoded JSON. Real gateways are not always tidy about it
(missing padding, URL-safe alphabet, a header name in another case, a body that
repeats the challenge), so the parser accepts those variants and fails with a
message that says what it actually saw.
"""

from __future__ import annotations

import base64
import binascii
import json
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional

from .config import NETWORK_LABELS, USDC
from .errors import ChallengeParseError
from .transport import Headers

HEADER_NAMES = ("payment-required", "x-payment-required", "x-402-payment-required")


def b64decode_loose(value: str) -> bytes:
    """Decode base64 that may be unpadded, URL-safe, or padded already."""
    if not isinstance(value, str):
        raise ValueError("expected a base64 string")
    text = value.strip()
    if text.startswith("data:"):  # tolerate a data: URL
        text = text.split(",", 1)[-1]
    text = text.strip().strip('"')
    text = text.replace("-", "+").replace("_", "/")
    padding = (-len(text)) % 4
    text += "=" * padding
    try:
        return base64.b64decode(text, validate=False)
    except (binascii.Error, ValueError) as exc:
        raise ValueError(f"not valid base64: {exc}") from exc


def b64encode_json(payload: Any) -> str:
    """Base64-encode JSON the way the x402 transport expects (no newlines)."""
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=False).encode("utf-8")
    return base64.b64encode(raw).decode("ascii")


@dataclass(frozen=True)
class PaymentRequirement:
    scheme: str
    network: str
    amount: str
    asset: str
    pay_to: str
    max_timeout_seconds: int
    extra: Dict[str, Any] = field(default_factory=dict)
    raw: Dict[str, Any] = field(default_factory=dict, repr=False)

    @property
    def network_label(self) -> str:
        return NETWORK_LABELS.get(self.network, self.network)

    @property
    def token(self) -> Optional[Dict[str, Any]]:
        usdc = USDC.get(self.network)
        if usdc and usdc["address"].lower() == self.asset.lower():
            return usdc
        return None

    @property
    def decimals(self) -> Optional[int]:
        token = self.token
        return token["decimals"] if token else None

    @property
    def symbol(self) -> str:
        token = self.token
        return token["symbol"] if token else "unknown token"

    @property
    def price_usd(self) -> Optional[Decimal]:
        """Price as a Decimal, or None when the asset (and so its decimals) is unknown."""
        if self.decimals is None:
            return None
        try:
            return Decimal(self.amount) / (Decimal(10) ** self.decimals)
        except (InvalidOperation, ValueError):
            return None

    @property
    def price_text(self) -> str:
        price = self.price_usd
        if price is None:
            asset = self.asset
            short = asset[:6] + "…" + asset[-4:] if len(asset) > 12 else asset
            return f"{self.amount} raw units of {short}"
        text = format(price.normalize(), "f")
        return f"${text} {self.symbol}"

    def to_accepted(self) -> Dict[str, Any]:
        """The requirement as the server sent it, for the payload's ``accepted`` field."""
        base = dict(self.raw) if self.raw else {
            "scheme": self.scheme,
            "network": self.network,
            "amount": self.amount,
            "asset": self.asset,
            "payTo": self.pay_to,
            "maxTimeoutSeconds": self.max_timeout_seconds,
            "extra": self.extra,
        }
        return base


@dataclass(frozen=True)
class PaymentRequired:
    x402_version: int
    error: str
    resource: Dict[str, Any]
    accepts: List[PaymentRequirement]
    extensions: Dict[str, Any] = field(default_factory=dict)
    raw: Dict[str, Any] = field(default_factory=dict, repr=False)

    def cheapest(self) -> Optional[PaymentRequirement]:
        priced = [r for r in self.accepts if r.price_usd is not None]
        if not priced:
            return self.accepts[0] if self.accepts else None
        return min(priced, key=lambda item: item.price_usd)

    def networks(self) -> List[str]:
        return [r.network for r in self.accepts]


def _requirement_from_dict(raw: Dict[str, Any]) -> PaymentRequirement:
    missing = [key for key in ("scheme", "network", "amount", "asset", "payTo") if not raw.get(key)]
    if missing:
        raise ChallengeParseError(
            "the payment challenge is missing required fields: " + ", ".join(missing),
            details={"requirement": raw},
        )
    amount = str(raw["amount"])
    if not amount.isdigit():
        raise ChallengeParseError(f"challenge amount is not an atomic-unit integer: {amount!r}")
    timeout = raw.get("maxTimeoutSeconds", 300)
    try:
        timeout_seconds = int(timeout)
    except (TypeError, ValueError):
        raise ChallengeParseError(f"maxTimeoutSeconds is not an integer: {timeout!r}")
    pay_to = str(raw["payTo"])
    if not pay_to:
        raise ChallengeParseError("payTo is empty")
    extra = raw.get("extra") or {}
    if not isinstance(extra, dict):
        raise ChallengeParseError("extra is not an object")
    return PaymentRequirement(
        scheme=str(raw["scheme"]),
        network=str(raw["network"]),
        amount=amount,
        asset=str(raw["asset"]),
        pay_to=pay_to,
        max_timeout_seconds=timeout_seconds,
        extra=extra,
        raw=dict(raw),
    )


def parse_challenge(headers: Headers, body=None, *, url: str = "") -> PaymentRequired:
    """Read the challenge from the response headers (or a JSON body fallback)."""
    document = None
    source = ""
    for name in HEADER_NAMES:
        value = headers.get(name)
        if not value:
            continue
        try:
            document = json.loads(b64decode_loose(value).decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise ChallengeParseError(
                f"the {name.upper()} header could not be decoded: {exc}",
                details={"header": name, "value_prefix": str(value)[:40]},
            )
        source = name.upper()
        break

    if document is None and isinstance(body, dict):
        if "accepts" in body and ("x402Version" in body or "resource" in body):
            document = body
            source = "response body"

    if document is None:
        raise ChallengeParseError(
            "the server answered 402 without a PAYMENT-REQUIRED header this client can read",
            details={"url": url, "header_names": headers.keys()},
        )

    if not isinstance(document, dict):
        raise ChallengeParseError("the payment challenge is not a JSON object")

    version = document.get("x402Version", 2)
    try:
        version_int = int(version)
    except (TypeError, ValueError):
        raise ChallengeParseError(f"x402Version is not a number: {version!r}")
    if version_int != 2:
        raise ChallengeParseError(
            f"this client speaks x402 v2 only; the server sent x402Version {version_int}",
            details={"source": source},
        )

    accepts_raw = document.get("accepts")
    if not isinstance(accepts_raw, list) or not accepts_raw:
        raise ChallengeParseError("the payment challenge lists no acceptable payment methods")
    accepts = [_requirement_from_dict(item) for item in accepts_raw]

    resource = document.get("resource") or {}
    if not isinstance(resource, dict):
        resource = {}
    extensions = document.get("extensions") or {}
    if not isinstance(extensions, dict):
        extensions = {}
    return PaymentRequired(
        x402_version=version_int,
        error=str(document.get("error") or ""),
        resource=resource,
        accepts=accepts,
        extensions=extensions,
        raw=document,
    )


def parse_settlement(headers: Headers) -> Optional[Dict[str, Any]]:
    """The ``PAYMENT-RESPONSE`` settlement report, if the server sent one."""
    for name in ("payment-response", "x-payment-response"):
        value = headers.get(name)
        if not value:
            continue
        try:
            document = json.loads(b64decode_loose(value).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return {"success": None, "raw": str(value)[:200], "parse_error": True}
        return document if isinstance(document, dict) else {"raw": document}
    return None


def reason_from_402(headers: Headers, body=None) -> str:
    """Why a paid retry was refused.

    Servers report it in three different places, and Blockchain IQ uses the
    third: the ``PAYMENT-RESPONSE`` settlement report, the body, or - when the
    payment never reached settlement - the ``error`` field of a fresh
    ``PAYMENT-REQUIRED`` challenge (``insufficient_funds: contract call failed
    ...``). All three are read here so the reason is never lost.
    """
    settlement = parse_settlement(headers)
    if settlement:
        for key in ("errorReason", "error_reason", "error", "message"):
            value = settlement.get(key)
            if value:
                return str(value)
    if isinstance(body, dict):
        for key in ("error", "message", "reason"):
            value = body.get(key)
            if value:
                return str(value)
    try:
        challenge = parse_challenge(headers, body)
    except ChallengeParseError:
        return ""
    return challenge.error

"""Blockchain IQ x402 v2 client, pure standard library.

Quick use::

    from biq_x402 import BiqClient, load_settings

    client = BiqClient(load_settings())
    free = client.get_free("sample")            # never asks for payment
    paid = client.get("brief")                  # $0.01, needs BIQ_PRIVATE_KEY

Everything a caller has to think about is in :class:`biq_x402.client.BiqClient`
and :class:`biq_x402.errors.X402Error`.
"""

from .challenge import PaymentRequired, PaymentRequirement, parse_challenge, parse_settlement
from .client import BiqClient, Result
from .config import NETWORKS, USDC, Settings, load_settings
from .errors import (
    BudgetExceeded,
    ChallengeParseError,
    ConfigError,
    HttpError,
    NoSignerConfigured,
    PaymentRejected,
    PriceTooHigh,
    TransportError,
    UnexpectedPaymentRequired,
    UnsupportedAsset,
    UnsupportedNetwork,
    UpstreamUnavailable,
    X402Error,
)
from .payment import PaymentPlan, build_payment, select_requirement
from .preflight import verify_payload
from .spend import LedgerEntry, SpendGuard

__version__ = "1.0.0"

__all__ = [
    "BiqClient",
    "Result",
    "Settings",
    "load_settings",
    "NETWORKS",
    "USDC",
    "PaymentRequired",
    "PaymentRequirement",
    "PaymentPlan",
    "parse_challenge",
    "parse_settlement",
    "select_requirement",
    "build_payment",
    "verify_payload",
    "SpendGuard",
    "LedgerEntry",
    "X402Error",
    "ConfigError",
    "NoSignerConfigured",
    "TransportError",
    "HttpError",
    "ChallengeParseError",
    "UnexpectedPaymentRequired",
    "UnsupportedNetwork",
    "UnsupportedAsset",
    "PriceTooHigh",
    "BudgetExceeded",
    "PaymentRejected",
    "UpstreamUnavailable",
    "__version__",
]

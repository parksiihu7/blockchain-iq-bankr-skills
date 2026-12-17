"""Exceptions for the Blockchain IQ x402 client.

Every failure mode the API can produce maps to one of these, so a skill can
tell "no money was spent" apart from "money may have moved" without parsing
strings:

* ``ConfigError`` / ``NoSignerConfigured`` - nothing was sent.
* ``ChallengeParseError`` - a 402 arrived that we could not read. Nothing spent.
* ``PriceTooHigh`` / ``BudgetExceeded`` / ``UnsupportedNetwork`` - refused
  before signing. Nothing spent.
* ``UpstreamUnavailable`` - the API said 503 (Blockchain IQ does not charge a
  503). Nothing spent.
* ``PaymentRejected`` - we signed and retried; the server refused the payment.
  ``guaranteed_not_settled`` is True when the server's own settlement report
  says so.
* ``TransportError`` - no HTTP response (timeout, DNS, connection reset). A
  payment may or may not have settled; ``may_have_settled`` is True.
"""

from __future__ import annotations


class X402Error(Exception):
    """Base class: ``message`` for humans, ``hint`` for the next step."""

    def __init__(self, message: str, *, hint: str = "", details: dict | None = None):
        super().__init__(message)
        self.message = message
        self.hint = hint
        self.details = details or {}

    def __str__(self) -> str:  # pragma: no cover - trivial
        if self.hint:
            return f"{self.message} ({self.hint})"
        return self.message


class ConfigError(X402Error):
    pass


class NoSignerConfigured(ConfigError):
    def __init__(self, message: str = "No wallet key configured for paid calls."):
        super().__init__(
            message,
            hint="set BIQ_PRIVATE_KEY to a Base wallet that holds USDC, or run with --free-only",
        )


class TransportError(X402Error):
    may_have_settled = False

    def __init__(self, message: str, *, hint: str = "", attempts: int = 1, details: dict | None = None):
        super().__init__(message, hint=hint, details=details)
        self.attempts = attempts


class HttpError(X402Error):
    def __init__(self, status: int, message: str, *, body: str = "", details: dict | None = None):
        super().__init__(message, details=details)
        self.status = status
        self.body = body


class ChallengeParseError(X402Error):
    def __init__(self, message: str, *, details: dict | None = None):
        super().__init__(
            message,
            hint="the server answered 402 without a readable PAYMENT-REQUIRED header; "
            "check that the path is a current x402 v2 resource",
            details=details,
        )


class UnexpectedPaymentRequired(X402Error):
    def __init__(self, path: str, price: str = ""):
        super().__init__(
            f"'{path}' asked for payment but is expected to be free."
            + (f" It quoted {price}." if price else ""),
            hint="check the path; free resources are listed at /api/x402/v1",
        )


class UnsupportedNetwork(X402Error):
    def __init__(self, network: str, offered: list | None = None):
        offered_text = ", ".join(offered or []) or "none"
        super().__init__(
            f"No usable payment rail for network '{network}'.",
            hint=f"rails offered by the server: {offered_text}. "
            "This client signs the EVM exact scheme (Base, Polygon); "
            "set BIQ_NETWORK to base or polygon.",
            details={"offered": offered or []},
        )


class UnsupportedAsset(X402Error):
    def __init__(self, network: str, assets: list | None = None):
        super().__init__(
            f"No allowlisted payment token on {network}.",
            hint="this client only pays USDC (the token x402 sellers quote on Base, "
            "Polygon and Base Sepolia); a challenge for another token is refused "
            "rather than signed",
            details={"assets": assets or []},
        )


class PriceTooHigh(X402Error):
    def __init__(self, price_usd: str, limit_usd: str, path: str = ""):
        super().__init__(
            f"{path or 'This resource'} costs ${price_usd}, above the ${limit_usd} per-call limit.",
            hint="raise --max-price-usd or BIQ_MAX_PRICE_USD only if the spend is intended",
        )
        self.price_usd = price_usd
        self.limit_usd = limit_usd


class BudgetExceeded(X402Error):
    def __init__(self, price_usd: str, remaining_usd: str, cap_usd: str):
        super().__init__(
            f"Spend cap reached: this call costs ${price_usd}, ${remaining_usd} of the "
            f"${cap_usd} budget is left.",
            hint="the cap is BIQ_MAX_SPEND_USD; paid calls stop here rather than overspend",
        )


class PaymentRejected(X402Error):
    def __init__(self, reason: str, *, guaranteed_not_settled: bool = True, details: dict | None = None):
        super().__init__(
            f"The payment was not accepted: {reason}",
            hint=""
            if guaranteed_not_settled
            else "settlement could not be confirmed; check the payer address before retrying",
            details=details,
        )
        self.reason = reason
        self.guaranteed_not_settled = guaranteed_not_settled
        self.may_have_settled = not guaranteed_not_settled


class UpstreamUnavailable(X402Error):
    """503: Blockchain IQ reports stale or missing data and does not charge."""

    def __init__(self, path: str, body: str = "", retry_after: str = ""):
        message = f"'{path}' has no current data right now (HTTP 503)."
        if retry_after:
            message += f" Retry-After: {retry_after}s."
        super().__init__(
            message,
            hint="Blockchain IQ does not charge a 503; try again later or use the free sample",
            details={"body": body[:500], "retry_after": retry_after},
        )
        self.retry_after = retry_after
        self.charged = False

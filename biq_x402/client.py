"""The x402 client: free reads, 402 handling, signed retry, settlement, ledger."""

from __future__ import annotations

import json
import time
import urllib.parse
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Dict, Mapping, Optional

from .challenge import PaymentRequired, PaymentRequirement, parse_challenge, parse_settlement
from . import resources
from .config import API_PREFIX, NETWORKS, Settings, load_settings
from .errors import (
    ChallengeParseError,
    HttpError,
    NoSignerConfigured,
    PaymentRejected,
    UnexpectedPaymentRequired,
    UpstreamUnavailable,
)
from .payment import PaymentPlan, build_payment, select_requirement
from .spend import LedgerEntry, SpendGuard
from .transport import Headers, Response, Transport


@dataclass
class Result:
    path: str
    url: str
    status: int
    data: Any
    paid: bool = False
    dry_run: bool = False
    requirement: Optional[PaymentRequirement] = None
    plan: Optional[PaymentPlan] = None
    challenge: Optional[PaymentRequired] = None
    settlement: Optional[Dict[str, Any]] = None
    headers: Optional[Headers] = None
    elapsed: float = 0.0

    @property
    def transaction(self) -> str:
        return str((self.settlement or {}).get("transaction") or "")

    @property
    def payer(self) -> str:
        return str((self.settlement or {}).get("payer") or (self.plan.from_address if self.plan else ""))

    @property
    def network(self) -> str:
        return str((self.settlement or {}).get("network") or (self.requirement.network if self.requirement else ""))

    @property
    def price_text(self) -> str:
        if self.requirement is None:
            return "free"
        return self.requirement.price_text

    @property
    def data_payload(self) -> Any:
        """The API's own payload: x402 responses wrap it in ``data``."""
        if isinstance(self.data, dict) and "data" in self.data:
            return self.data["data"]
        return self.data

    def summary(self) -> Dict[str, Any]:
        summary = {
            "path": self.path,
            "status": self.status,
            "paid": self.paid,
            "price": self.price_text,
            "network": self.network,
            "payer": self.payer,
            "transaction": self.transaction,
            "elapsed_ms": round(self.elapsed * 1000),
        }
        if self.dry_run and self.plan is not None:
            summary["dry_run"] = True
            summary["payload_header_bytes"] = len(self.plan.header_value)
            summary["plan"] = self.plan.summary()
        return summary


class BiqClient:
    """Small, explicit client. One instance = one budget."""

    def __init__(self, settings: Optional[Settings] = None, *, transport: Optional[Transport] = None,
                 guard: Optional[SpendGuard] = None):
        self.settings = settings or load_settings()
        replay = (self.settings.env or {}).get("BIQ_REPLAY")
        if transport is None and replay:
            from .replay import ReplayTransport

            transport = ReplayTransport(replay)  # type: ignore[assignment]
        self.transport = transport or Transport(
            timeout=self.settings.timeout,
            retries=self.settings.retries,
            user_agent=self.settings.user_agent,
        )
        self.guard = guard or SpendGuard(
            cap_usd=self.settings.max_spend_usd,
            max_price_usd=self.settings.max_price_usd,
            ledger_path=self.settings.ledger_path,
        )

    # ------------------------------------------------------------------ urls
    def url_for(self, path: str, params: Optional[Mapping[str, Any]] = None) -> str:
        path = resources.resolve(path)
        path, params = resources.apply_path_params(path, dict(params or {}))
        if path.startswith("http://") or path.startswith("https://"):
            url = path
        elif path.startswith(API_PREFIX):
            url = self.settings.base_url.rstrip("/") + path
        elif path.startswith("/"):
            url = self.settings.base_url.rstrip("/") + path
        else:
            url = self.settings.api_root + "/" + path.lstrip("/")
        if params:
            query = urllib.parse.urlencode({k: v for k, v in params.items() if v is not None}, doseq=True)
            if query:
                url += ("&" if "?" in url else "?") + query
        return url

    # -------------------------------------------------------------- requests
    def get_free(self, path: str, params: Optional[Mapping[str, Any]] = None) -> Result:
        """GET a resource that must not ask for payment."""
        path = resources.resolve(path)
        url = self.url_for(path, params)
        started = time.monotonic()
        response = self.transport.get(url)
        elapsed = time.monotonic() - started
        if response.status == 200:
            return Result(path=path, url=url, status=200, data=response.json(), headers=response.headers,
                          elapsed=elapsed)
        if response.status == 402:
            price = ""
            try:
                challenge = parse_challenge(response.headers, response.json(), url=url)
                price = challenge.cheapest().price_text if challenge.cheapest() else ""
            except ChallengeParseError:
                pass
            raise UnexpectedPaymentRequired(path, price)
        self._raise_for_status(path, response)

    def probe(self, path: str, params: Optional[Mapping[str, Any]] = None) -> Result:
        """Read the challenge for a paid resource without paying (no key needed)."""
        path = resources.resolve(path)
        url = self.url_for(path, params)
        started = time.monotonic()
        response = self.transport.get(url)
        elapsed = time.monotonic() - started
        if response.status == 200:
            return Result(path=path, url=url, status=200, data=response.json(), headers=response.headers,
                          elapsed=elapsed)
        if response.status != 402:
            self._raise_for_status(path, response)
        challenge = parse_challenge(response.headers, response.json(), url=url)
        return Result(path=path, url=url, status=402, data=response.json(), challenge=challenge,
                      headers=response.headers, elapsed=elapsed)

    def get(self, path: str, params: Optional[Mapping[str, Any]] = None, *, max_price_usd: Optional[float] = None,
            dry_run: bool = False, network: Optional[str] = None,
            allow_payment: bool = True) -> Result:
        """GET a resource, paying via x402 when the server asks (and only then)."""
        path = resources.resolve(path)
        url = self.url_for(path, params)
        started = time.monotonic()
        response = self.transport.get(url)
        elapsed = time.monotonic() - started

        if response.status == 200:
            return Result(path=path, url=url, status=200, data=response.json(), headers=response.headers,
                          elapsed=elapsed)
        if response.status != 402:
            self._raise_for_status(path, response)

        challenge = parse_challenge(response.headers, response.json(), url=url)
        if not allow_payment:
            return Result(path=path, url=url, status=402, data=response.json(), challenge=challenge,
                          headers=response.headers, elapsed=elapsed)

        target_network = network or self.settings.network
        requirement = select_requirement(
            challenge,
            network=target_network,
            max_price_usd=max_price_usd if max_price_usd is not None else self.settings.max_price_usd,
        )

        if self.settings.private_key is None:
            raise NoSignerConfigured(
                f"'{path}' costs {requirement.price_text} and no wallet key is configured."
            )

        self.guard.check(requirement.price_usd, path)
        plan = build_payment(challenge, requirement, private_key=self.settings.private_key)

        if dry_run:
            return Result(path=path, url=url, status=402, data=response.json(), dry_run=True,
                          requirement=requirement, plan=plan, challenge=challenge,
                          headers=response.headers, elapsed=elapsed)

        self.guard.reserve(requirement.price_usd)
        return self.submit(url, plan, challenge, path=path, started=started)

    def submit(self, url: str, plan: PaymentPlan, challenge: PaymentRequired, *, path: str,
               started: Optional[float] = None) -> Result:
        """Send the signed payment and interpret the answer."""
        started = started or time.monotonic()
        response = self.transport.get(url, headers={"PAYMENT-SIGNATURE": plan.header_value})
        elapsed = time.monotonic() - started
        settlement = parse_settlement(response.headers)

        if response.status == 200:
            self._record(path, plan, settlement, status="settled")
            return Result(path=path, url=url, status=200, data=response.json(), paid=True,
                          requirement=plan.requirement, plan=plan, challenge=challenge,
                          settlement=settlement, headers=response.headers, elapsed=elapsed)

        if response.status == 402:
            reason = _reason(settlement, response)
            self._record(path, plan, settlement, status="rejected", reason=reason)
            raise PaymentRejected(
                reason,
                guaranteed_not_settled=True,
                details={
                    "path": path,
                    "settlement": settlement,
                    "body": response.body_snippet(),
                    "price": plan.price_text,
                },
            )

        if response.status == 503:
            self._record(path, plan, settlement, status="rejected", reason="503 no current data")
            raise UpstreamUnavailable(path, response.body_snippet(), response.headers.get("retry-after") or "")

        if response.status in (400, 401, 403, 404, 422):
            reason = _reason(settlement, response)
            self._record(path, plan, settlement, status="rejected", reason=reason)
            raise PaymentRejected(reason, guaranteed_not_settled=True,
                                  details={"status": response.status, "body": response.body_snippet(),
                                           "settlement": settlement})
        self._raise_for_status(path, response)

    # ----------------------------------------------------------------- helpers
    def _record(self, path: str, plan: PaymentPlan, settlement: Optional[Dict[str, Any]], *, status: str,
                reason: str = "") -> None:
        settlement = settlement or {}
        self.guard.record(
            LedgerEntry(
                ts=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                path=path,
                price_usd=_price_str(plan.price_usd),
                status=status,
                network=str(settlement.get("network") or plan.requirement.network),
                payer=str(settlement.get("payer") or plan.from_address),
                pay_to=plan.to_address,
                transaction=str(settlement.get("transaction") or ""),
                reason=reason,
            )
        )

    def _raise_for_status(self, path: str, response: Response):
        if response.status == 503:
            raise UpstreamUnavailable(path, response.body_snippet(),
                                      response.headers.get("retry-after") or "")
        body = response.json()
        message = ""
        if isinstance(body, dict):
            message = str(body.get("error") or body.get("message") or "")
        raise HttpError(
            response.status,
            f"'{path}' answered HTTP {response.status}"
            + (f": {message}" if message else "")
            + (f" — {response.body_snippet(160)}" if not message and response.text else ""),
            body=response.body_snippet(400),
            details={"url": response.url},
        )

    # ----------------------------------------------------------------- output
    def spend_summary(self) -> Dict[str, Any]:
        return self.guard.summary()


def _price_str(price: Optional[Decimal]) -> str:
    if price is None:
        return ""
    return format(price.normalize(), "f")


def _reason(settlement: Optional[Dict[str, Any]], response: Response) -> str:
    if settlement:
        for key in ("errorReason", "error_reason", "error", "message"):
            value = settlement.get(key)
            if value:
                return str(value)
    body = response.json()
    if isinstance(body, dict):
        for key in ("error", "message", "reason"):
            value = body.get(key)
            if value:
                return str(value)
    try:
        challenge = parse_challenge(response.headers, body)
    except ChallengeParseError:
        return f"HTTP {response.status}"
    return challenge.error or f"HTTP {response.status}"


def format_result(result: Result, *, raw: bool = False) -> str:
    """Compact text a human (or an agent's log) can read."""
    lines = []
    if result.paid:
        lines.append(
            f"paid {result.price_text} on {result.network or 'unknown'} — tx {result.transaction or 'not reported'}"
        )
        if result.payer:
            lines.append(f"payer {result.payer}")
    else:
        lines.append(f"free ({result.path})")
    if raw:
        lines.append(json.dumps(result.data, indent=2, ensure_ascii=False))
    return "\n".join(lines)


def load_json_file(path: str):
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def network_choices() -> Dict[str, str]:
    return dict(NETWORKS)

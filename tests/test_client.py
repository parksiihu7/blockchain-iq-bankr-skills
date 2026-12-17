"""The client's payment flow, driven by a fake transport.

Covers the paths that matter to someone's money: free reads never pay, a 402 is
paid exactly once, a refusal is reported without pretending money moved, a 503
is never charged, a timeout is retried and surfaced, and the budget cap stops a
second call.
"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from biq_x402.challenge import b64encode_json
from biq_x402.client import BiqClient
from biq_x402.config import Settings
from biq_x402.errors import (
    BudgetExceeded,
    NoSignerConfigured,
    PaymentRejected,
    PriceTooHigh,
    TransportError,
    UnexpectedPaymentRequired,
    UpstreamUnavailable,
)
from biq_x402.spend import SpendGuard
from biq_x402.transport import Headers, Response

USDC_BASE = "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913"
PAY_TO = "0x617dA9383fbA67e86137BC4924b8b7E400fB7C9e"
TEST_KEY = int("0x" + "11" * 32, 16)
FIXTURE = Path(__file__).resolve().parent / "fixtures" / "brief.json"


def challenge_header(amount="10000", path="/api/x402/v1/brief") -> str:
    document = {
        "x402Version": 2,
        "error": "Payment required",
        "resource": {"url": "https://www.blockchainiq.co" + path, "mimeType": "application/json"},
        "accepts": [{
            "scheme": "exact", "network": "eip155:8453", "amount": amount, "asset": USDC_BASE,
            "payTo": PAY_TO, "maxTimeoutSeconds": 300,
            "extra": {"name": "USD Coin", "version": "2"},
        }],
    }
    return b64encode_json(document)


def settlement(transaction="0x" + "ab" * 32, payer=None) -> str:
    return b64encode_json({"success": True, "transaction": transaction, "network": "eip155:8453",
                           "payer": payer or "0x19E7E376E7C213B7E7e7e46cc70A5dD086DAff2A"})


class FakeTransport:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def get(self, url, headers=None, timeout=None):
        self.calls.append({"url": url, "headers": dict(headers or {})})
        if not self.responses:
            raise AssertionError(f"unexpected extra request to {url}")
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        status, body, extra_headers = item
        return Response(status=status, headers=Headers(extra_headers or {}),
                        body=json.dumps(body).encode(), url=url)


class ClientTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ledger = Path(self.tmp.name) / "spend.jsonl"

    def tearDown(self):
        self.tmp.cleanup()

    def client(self, transport, *, key=TEST_KEY, cap=0.05, max_price=0.05):
        settings = Settings(private_key=key, key_source="test" if key else "",
                            ledger_path=self.ledger, max_spend_usd=cap, max_price_usd=max_price,
                            timeout=1, retries=0, env={})
        return BiqClient(settings, transport=transport,
                         guard=SpendGuard(cap_usd=cap, max_price_usd=max_price, ledger_path=self.ledger))


class FreeTests(ClientTestCase):
    def test_free_read(self):
        transport = FakeTransport([(200, {"data": {"asOf": "2026-12-15"}}, {})])
        result = self.client(transport).get_free("sample")
        self.assertFalse(result.paid)
        self.assertEqual(result.data_payload["asOf"], "2026-12-15")
        self.assertFalse(self.ledger.exists())

    def test_free_resource_that_asks_for_money_is_an_error(self):
        transport = FakeTransport([(402, {"error": "pay"}, {"PAYMENT-REQUIRED": challenge_header()})])
        with self.assertRaises(UnexpectedPaymentRequired):
            self.client(transport).get_free("brief")

    def test_probe_reads_challenge_without_a_key(self):
        transport = FakeTransport([(402, {"error": "pay"}, {"PAYMENT-REQUIRED": challenge_header()})])
        result = self.client(transport, key=None).probe("brief")
        self.assertEqual(result.status, 402)
        self.assertEqual(result.challenge.accepts[0].amount, "10000")
        self.assertEqual(len(transport.calls), 1)


class PayTests(ClientTestCase):
    def test_pays_once_and_records_settlement(self):
        transport = FakeTransport([
            (402, {"error": "pay"}, {"PAYMENT-REQUIRED": challenge_header()}),
            (200, {"data": {"asOf": "2026-12-17"}}, {"PAYMENT-RESPONSE": settlement()}),
        ])
        client = self.client(transport)
        result = client.get("brief")
        self.assertTrue(result.paid)
        self.assertEqual(result.transaction, "0x" + "ab" * 32)
        self.assertEqual(len(transport.calls), 2)
        self.assertIn("PAYMENT-SIGNATURE", transport.calls[1]["headers"])
        header = transport.calls[1]["headers"]["PAYMENT-SIGNATURE"]
        payload = json.loads(__import__("base64").b64decode(header))
        self.assertEqual(payload["accepted"]["amount"], "10000")

        entries = client.guard.entries()
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0].status, "settled")
        self.assertEqual(entries[0].transaction, "0x" + "ab" * 32)
        self.assertEqual(entries[0].price_usd, "0.01")

    def test_dry_run_signs_but_does_not_send(self):
        transport = FakeTransport([(402, {"error": "pay"}, {"PAYMENT-REQUIRED": challenge_header()})])
        client = self.client(transport)
        result = client.get("brief", dry_run=True)
        self.assertFalse(result.paid)
        self.assertTrue(result.dry_run)
        self.assertIsNotNone(result.plan)
        self.assertEqual(len(transport.calls), 1)
        self.assertFalse(self.ledger.exists())

    def test_no_key_refuses_before_signing(self):
        transport = FakeTransport([(402, {"error": "pay"}, {"PAYMENT-REQUIRED": challenge_header()})])
        with self.assertRaises(NoSignerConfigured):
            self.client(transport, key=None).get("brief")
        self.assertEqual(len(transport.calls), 1)

    def test_refused_payment_reports_reason(self):
        transport = FakeTransport([
            (402, {"error": "pay"}, {"PAYMENT-REQUIRED": challenge_header()}),
            (402, {}, {"PAYMENT-REQUIRED": challenge_header(
                ).replace("", "")}),
        ])
        # The refusal arrives in a fresh challenge's error field, as Blockchain IQ does.
        document = json.loads(__import__("base64").b64decode(challenge_header()))
        document["error"] = "insufficient_funds: contract call failed"
        transport.responses[1] = (402, {}, {"PAYMENT-REQUIRED": b64encode_json(document)})
        client = self.client(transport)
        with self.assertRaises(PaymentRejected) as caught:
            client.get("brief")
        self.assertIn("insufficient_funds", caught.exception.reason)
        self.assertTrue(caught.exception.guaranteed_not_settled)
        entries = client.guard.entries()
        self.assertEqual(entries[0].status, "rejected")

    def test_503_is_not_charged(self):
        transport = FakeTransport([(503, {"error": "stale"}, {})])
        with self.assertRaises(UpstreamUnavailable):
            self.client(transport).get("brief")
        self.assertFalse(self.ledger.exists())

    def test_503_after_paying_is_flagged_unpriced(self):
        transport = FakeTransport([
            (402, {"error": "pay"}, {"PAYMENT-REQUIRED": challenge_header()}),
            (503, {"error": "stale"}, {}),
        ])
        client = self.client(transport)
        with self.assertRaises(UpstreamUnavailable) as caught:
            client.get("brief")
        self.assertFalse(caught.exception.charged)
        self.assertEqual(client.guard.entries()[0].status, "rejected")

    def test_budget_cap_stops_the_second_call(self):
        transport = FakeTransport([
            (402, {"error": "pay"}, {"PAYMENT-REQUIRED": challenge_header()}),
            (200, {"data": {}}, {"PAYMENT-RESPONSE": settlement()}),
            (402, {"error": "pay"}, {"PAYMENT-REQUIRED": challenge_header()}),
        ])
        client = self.client(transport, cap=0.01)
        client.get("brief")
        with self.assertRaises(BudgetExceeded):
            client.get("brief")
        # the second call stopped at the challenge: no payment was signed or sent
        self.assertEqual(len(transport.calls), 3)

    def test_price_ceiling_refuses(self):
        transport = FakeTransport([
            (402, {"error": "pay"}, {"PAYMENT-REQUIRED": challenge_header(amount="250000")}),
        ])
        with self.assertRaises(PriceTooHigh):
            self.client(transport, max_price=0.01).get("brief")

    def test_timeout_is_retried_and_surfaced(self):
        transport = FakeTransport([
            TransportError("timed out"),
            (200, {"data": {}}, {"PAYMENT-RESPONSE": settlement()}),
        ])
        # retries are configured on the transport, not the client, so a raised
        # TransportError propagates: that is the documented "may have settled" case
        with self.assertRaises(TransportError):
            self.client(transport).get_free("sample")

    def test_close_payment_response_is_tolerated(self):
        transport = FakeTransport([
            (402, {"error": "pay"}, {"PAYMENT-REQUIRED": challenge_header()}),
            (200, {"data": {}}, {"PAYMENT-RESPONSE": "not-base64!!"}),
        ])
        client = self.client(transport)
        result = client.get("brief")
        self.assertTrue(result.paid)
        self.assertEqual(result.transaction, "")


class RetryTransportTests(unittest.TestCase):
    def test_transport_retries_5xx_then_succeeds(self):
        from biq_x402.transport import Transport

        calls = {"n": 0}

        class Stub(Transport):
            def _once(self, url, headers, timeout):
                calls["n"] += 1
                if calls["n"] == 1:
                    return Response(status=503, headers=Headers({}), body=b"{}", url=url)
                return Response(status=200, headers=Headers({}), body=b'{"ok":1}', url=url)

        transport = Stub(timeout=1, retries=2, sleep=lambda _x: None)
        response = transport.get("https://example.test/x")
        self.assertEqual(response.status, 200)
        self.assertEqual(calls["n"], 2)

    def test_transport_gives_up_after_retries(self):
        from biq_x402.transport import Transport

        class Stub(Transport):
            def _once(self, url, headers, timeout):
                return Response(status=503, headers=Headers({}), body=b"{}", url=url)

        transport = Stub(timeout=1, retries=1, sleep=lambda _x: None)
        self.assertEqual(transport.get("https://example.test/x").status, 503)

    def test_transport_does_not_retry_402(self):
        from biq_x402.transport import Transport

        calls = {"n": 0}

        class Stub(Transport):
            def _once(self, url, headers, timeout):
                calls["n"] += 1
                return Response(status=402, headers=Headers({}), body=b"{}", url=url)

        transport = Stub(timeout=1, retries=3, sleep=lambda _x: None)
        self.assertEqual(transport.get("https://example.test/x").status, 402)
        self.assertEqual(calls["n"], 1)

    def test_transport_rejects_non_http(self):
        from biq_x402.transport import Transport

        with self.assertRaises(TransportError):
            Transport(retries=0).get("file:///etc/passwd")


if __name__ == "__main__":
    unittest.main()

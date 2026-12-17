"""The zero-cost preflight: classification and a full handshake against a replay."""

from __future__ import annotations

import base64
import json
import tempfile
import unittest
from pathlib import Path

from biq_x402.challenge import b64encode_json
from biq_x402.client import BiqClient
from biq_x402.config import Settings
from biq_x402.preflight import classify, verify_payload
from biq_x402.spend import SpendGuard
from biq_x402.transport import Headers, Response

FIXTURES = Path(__file__).resolve().parent / "fixtures"
USDC_BASE = "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913"
PAY_TO = "0x617dA9383fbA67e86137BC4924b8b7E400fB7C9e"


def challenge(error="Payment required") -> str:
    document = {
        "x402Version": 2,
        "error": error,
        "resource": {"url": "https://www.blockchainiq.co/api/x402/v1/brief", "mimeType": "application/json"},
        "accepts": [{
            "scheme": "exact", "network": "eip155:8453", "amount": "10000", "asset": USDC_BASE,
            "payTo": PAY_TO, "maxTimeoutSeconds": 300, "extra": {"name": "USD Coin", "version": "2"},
        }],
    }
    return b64encode_json(document)


class TwoStepTransport:
    """402 first, then whatever the test wants the server to say to the payment."""

    def __init__(self, second):
        self.second = second
        self.calls = []

    def get(self, url, headers=None, timeout=None):
        self.calls.append(dict(headers or {}))
        if len(self.calls) == 1:
            return Response(402, Headers({"PAYMENT-REQUIRED": challenge()}), b"{}", url)
        status, headers, body = self.second
        return Response(status, Headers(headers), body, url)


class ClassifyTests(unittest.TestCase):
    def test_funds(self):
        self.assertEqual(classify("insufficient_funds: contract call failed: reverted"), "funds")
        self.assertEqual(classify("Invalid Exact EVM payload: insufficient balance"), "funds")

    def test_signature(self):
        self.assertEqual(classify("invalid_signature"), "signature")
        self.assertEqual(classify("malformed payment payload"), "signature")

    def test_other_families(self):
        self.assertEqual(classify("payment expired: valid_before passed"), "time")
        self.assertEqual(classify("unsupported_network"), "network")
        self.assertEqual(classify("nonce already used"), "nonce")
        self.assertEqual(classify("something else entirely"), "unknown")


class PreflightTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ledger = Path(self.tmp.name) / "spend.jsonl"

    def tearDown(self):
        self.tmp.cleanup()

    def client(self, transport):
        settings = Settings(private_key=None, ledger_path=self.ledger, max_spend_usd=0.05,
                            max_price_usd=0.05, timeout=1, retries=0, env={})
        return BiqClient(settings, transport=transport,
                         guard=SpendGuard(cap_usd=0.05, ledger_path=self.ledger))

    def test_unfunded_refusal_means_the_payload_was_accepted(self):
        transport = TwoStepTransport((402, {"PAYMENT-REQUIRED": challenge(
            "insufficient_funds: contract call failed: unable to call contract: execution reverted")}, b"{}"))
        report = verify_payload(self.client(transport), "brief")
        self.assertEqual(report.verdict, "payload-accepted")
        self.assertTrue(report.ok)
        # a real payment header was sent, from a throwaway address
        self.assertIn("PAYMENT-SIGNATURE", transport.calls[1])
        payload = json.loads(base64.b64decode(transport.calls[1]["PAYMENT-SIGNATURE"]))
        self.assertEqual(payload["payload"]["authorization"]["value"], "10000")
        # nothing was recorded in the ledger: no money could move
        self.assertFalse(self.ledger.exists())

    def test_signature_refusal_is_a_failure(self):
        transport = TwoStepTransport((402, {"PAYMENT-REQUIRED": challenge("invalid_signature")}, b"{}"))
        report = verify_payload(self.client(transport), "brief")
        self.assertEqual(report.verdict, "rejected")
        self.assertFalse(report.ok)

    def test_free_resource_has_nothing_to_verify(self):
        class FreeTransport:
            def get(self, url, headers=None, timeout=None):
                return Response(200, Headers({}), b'{"data":{}}', url)

        report = verify_payload(self.client(FreeTransport()), "brief")
        self.assertEqual(report.verdict, "no-challenge")

    def test_settlement_after_unfunded_key_is_flagged(self):
        transport = TwoStepTransport((200, {}, json.dumps({"data": {}}).encode()))
        report = verify_payload(self.client(transport), "brief")
        self.assertEqual(report.verdict, "settled-unexpectedly")

    def test_report_summary_is_json_friendly(self):
        transport = TwoStepTransport((402, {"PAYMENT-REQUIRED": challenge("insufficient_funds")}, b"{}"))
        report = verify_payload(self.client(transport), "brief")
        json.dumps(report.summary())


if __name__ == "__main__":
    unittest.main()

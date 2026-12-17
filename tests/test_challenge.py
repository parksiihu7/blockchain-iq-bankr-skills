"""Parsing the 402 challenge, the settlement report and the refusal reason.

The real header used here was captured from
``GET https://www.blockchainiq.co/api/x402/v1/brief`` on 2026-12-17 and is stored
in ``tests/fixtures/brief.json``.
"""

from __future__ import annotations

import base64
import json
import unittest
from pathlib import Path

from biq_x402.challenge import (
    b64decode_loose,
    b64encode_json,
    parse_challenge,
    parse_settlement,
    reason_from_402,
)
from biq_x402.errors import ChallengeParseError
from biq_x402.transport import Headers

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def real_header() -> str:
    document = json.loads((FIXTURES / "brief.json").read_text(encoding="utf-8"))
    for entry in document["responses"]:
        if entry.get("status") == 402:
            return entry["headers"]["payment-required"]
    raise AssertionError("no 402 entry in the fixture")


def challenge_document(**overrides) -> dict:
    document = {
        "x402Version": 2,
        "error": "Payment required",
        "resource": {"url": "https://example.test/resource", "mimeType": "application/json"},
        "accepts": [
            {
                "scheme": "exact",
                "network": "eip155:8453",
                "amount": "10000",
                "asset": "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913",
                "payTo": "0x617dA9383fbA67e86137BC4924b8b7E400fB7C9e",
                "maxTimeoutSeconds": 300,
                "extra": {"name": "USD Coin", "version": "2"},
            }
        ],
    }
    document.update(overrides)
    return document


def headers_with(document: dict, name: str = "PAYMENT-REQUIRED") -> Headers:
    return Headers({name: b64encode_json(document)})


class DecodeTests(unittest.TestCase):
    def test_round_trip(self):
        payload = {"a": 1, "b": "토큰"}
        self.assertEqual(json.loads(b64decode_loose(b64encode_json(payload))), payload)

    def test_missing_padding(self):
        raw = base64.b64encode(b'{"x":1}').decode().rstrip("=")
        self.assertEqual(json.loads(b64decode_loose(raw)), {"x": 1})

    def test_url_safe_alphabet(self):
        raw = base64.urlsafe_b64encode(b'{"x":"??>>"}').decode()
        self.assertEqual(json.loads(b64decode_loose(raw)), {"x": "??>>"})

    def test_quoted_header_value(self):
        self.assertEqual(json.loads(b64decode_loose('"' + b64encode_json({"x": 2}) + '"')), {"x": 2})


class ChallengeTests(unittest.TestCase):
    def test_parses_the_live_header(self):
        challenge = parse_challenge(Headers({"PAYMENT-REQUIRED": real_header()}))
        self.assertEqual(challenge.x402_version, 2)
        self.assertEqual(len(challenge.accepts), 3)
        networks = challenge.networks()
        self.assertIn("eip155:8453", networks)
        self.assertIn("solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp", networks)
        self.assertIn("eip155:137", networks)

        base = next(item for item in challenge.accepts if item.network == "eip155:8453")
        self.assertEqual(base.amount, "10000")
        self.assertEqual(str(base.price_usd), "0.01")
        self.assertEqual(base.symbol, "USDC")
        self.assertEqual(base.extra["name"], "USD Coin")
        self.assertEqual(base.pay_to, "0x617dA9383fbA67e86137BC4924b8b7E400fB7C9e")
        self.assertEqual(challenge.cheapest().network, "eip155:8453")

    def test_header_name_is_case_insensitive(self):
        document = challenge_document()
        for name in ("payment-required", "Payment-Required", "X-PAYMENT-REQUIRED"):
            challenge = parse_challenge(headers_with(document, name))
            self.assertEqual(challenge.accepts[0].amount, "10000")

    def test_body_fallback(self):
        document = challenge_document()
        challenge = parse_challenge(Headers({}), body=document)
        self.assertEqual(challenge.accepts[0].pay_to, "0x617dA9383fbA67e86137BC4924b8b7E400fB7C9e")

    def test_missing_header(self):
        with self.assertRaises(ChallengeParseError):
            parse_challenge(Headers({"content-type": "application/json"}), body={})

    def test_rejects_v1(self):
        document = challenge_document(x402Version=1)
        with self.assertRaises(ChallengeParseError) as caught:
            parse_challenge(headers_with(document))
        self.assertIn("v2", str(caught.exception))

    def test_empty_accepts(self):
        with self.assertRaises(ChallengeParseError):
            parse_challenge(headers_with(challenge_document(accepts=[])))

    def test_missing_field_names_the_field(self):
        document = challenge_document()
        del document["accepts"][0]["payTo"]
        with self.assertRaises(ChallengeParseError) as caught:
            parse_challenge(headers_with(document))
        self.assertIn("payTo", str(caught.exception))

    def test_non_integer_amount(self):
        document = challenge_document()
        document["accepts"][0]["amount"] = "0.01"
        with self.assertRaises(ChallengeParseError):
            parse_challenge(headers_with(document))

    def test_unknown_asset_price_is_none(self):
        document = challenge_document()
        document["accepts"][0]["asset"] = "0x" + "99" * 20
        challenge = parse_challenge(headers_with(document))
        self.assertIsNone(challenge.accepts[0].price_usd)
        self.assertIn("raw units", challenge.accepts[0].price_text)


class SettlementTests(unittest.TestCase):
    def test_success_report(self):
        document = {"success": True, "transaction": "0xabc", "network": "eip155:8453", "payer": "0x1"}
        headers = Headers({"PAYMENT-RESPONSE": b64encode_json(document)})
        self.assertEqual(parse_settlement(headers)["transaction"], "0xabc")

    def test_absent(self):
        self.assertIsNone(parse_settlement(Headers({})))

    def test_undecodable(self):
        parsed = parse_settlement(Headers({"PAYMENT-RESPONSE": "not base64 at all"}))
        self.assertTrue(parsed.get("parse_error"))

    def test_reason_from_settlement(self):
        document = {"success": False, "errorReason": "invalid_signature"}
        headers = Headers({"PAYMENT-RESPONSE": b64encode_json(document)})
        self.assertEqual(reason_from_402(headers), "invalid_signature")

    def test_reason_from_fresh_challenge(self):
        """Blockchain IQ reports a refused payment in a new PAYMENT-REQUIRED header."""
        document = challenge_document(error="insufficient_funds: contract call failed: reverted")
        self.assertEqual(reason_from_402(headers_with(document), {}),
                         "insufficient_funds: contract call failed: reverted")

    def test_reason_from_body(self):
        self.assertEqual(reason_from_402(Headers({}), {"error": "no funds"}), "no funds")

    def test_reason_absent(self):
        self.assertEqual(reason_from_402(Headers({}), {}), "")


if __name__ == "__main__":
    unittest.main()

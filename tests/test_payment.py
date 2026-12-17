"""Choosing a rail and building the PAYMENT-SIGNATURE payload."""

from __future__ import annotations

import base64
import json
import unittest

from biq_x402.challenge import PaymentRequirement, b64encode_json, parse_challenge
from biq_x402.config import USDC
from biq_x402.errors import ChallengeParseError, PriceTooHigh, UnsupportedAsset, UnsupportedNetwork
from biq_x402.payment import build_payment, decode_payment_header, describe_rails, select_requirement
from biq_x402.transport import Headers

USDC_BASE = USDC["eip155:8453"]["address"]
USDC_POLYGON = USDC["eip155:137"]["address"]
PAY_TO = "0x617dA9383fbA67e86137BC4924b8b7E400fB7C9e"
TEST_KEY = int("0x" + "11" * 32, 16)
TEST_ADDRESS = "0x19E7E376E7C213B7E7e7e46cc70A5dD086DAff2A"


def rail(network="eip155:8453", amount="10000", asset=USDC_BASE, scheme="exact", **extra):
    body = {
        "scheme": scheme,
        "network": network,
        "amount": amount,
        "asset": asset,
        "payTo": PAY_TO,
        "maxTimeoutSeconds": 300,
        "extra": extra or {"name": "USD Coin", "version": "2"},
    }
    return body


def challenge(rails, **overrides):
    document = {
        "x402Version": 2,
        "error": "Payment required",
        "resource": {"url": "https://www.blockchainiq.co/api/x402/v1/brief",
                     "description": "Market brief", "mimeType": "application/json"},
        "accepts": rails,
    }
    document.update(overrides)
    return parse_challenge(Headers({"PAYMENT-REQUIRED": b64encode_json(document)}))


class SelectionTests(unittest.TestCase):
    def test_prefers_base_even_when_polygon_is_listed_first(self):
        parsed = challenge([rail("eip155:137"), rail("eip155:8453")])
        chosen = select_requirement(parsed, network="base")
        self.assertEqual(chosen.network, "eip155:8453")

    def test_polygon_when_asked(self):
        parsed = challenge([rail("eip155:8453"), rail("eip155:137", asset=USDC_POLYGON)])
        self.assertEqual(select_requirement(parsed, network="polygon").network, "eip155:137")

    def test_solana_only_rail_is_refused_clearly(self):
        parsed = challenge([rail("solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp",
                                 asset="EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v")])
        with self.assertRaises(UnsupportedNetwork) as caught:
            select_requirement(parsed, network="base")
        self.assertIn("solana", str(caught.exception))

    def test_unknown_asset_is_refused(self):
        parsed = challenge([rail(asset="0x" + "99" * 20)])
        with self.assertRaises(UnsupportedAsset):
            select_requirement(parsed, network="base")

    def test_price_ceiling(self):
        parsed = challenge([rail(amount="250000")])  # $0.25
        with self.assertRaises(PriceTooHigh) as caught:
            select_requirement(parsed, network="base", max_price_usd=0.01)
        self.assertIn("0.25", str(caught.exception))
        self.assertEqual(select_requirement(parsed, network="base", max_price_usd=0.25).amount, "250000")

    def test_cheapest_preference(self):
        parsed = challenge([rail(amount="50000"), rail(amount="10000")])
        self.assertEqual(select_requirement(parsed, network="base", prefer_cheapest=True).amount, "10000")

    def test_non_exact_scheme_is_skipped(self):
        parsed = challenge([rail(scheme="upto"), rail()])
        self.assertEqual(select_requirement(parsed, network="base").scheme, "exact")

    def test_all_non_exact_is_an_error(self):
        parsed = challenge([rail(scheme="upto")])
        with self.assertRaises(ChallengeParseError):
            select_requirement(parsed, network="base")

    def test_rails_table(self):
        parsed = challenge([rail(), rail("eip155:137", asset=USDC_POLYGON)])
        rows = describe_rails(parsed)
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(row["signable"] for row in rows))


class PayloadTests(unittest.TestCase):
    def setUp(self):
        self.parsed = challenge([rail()])
        self.requirement = select_requirement(self.parsed, network="base")
        self.plan = build_payment(self.parsed, self.requirement, private_key=TEST_KEY,
                                  now=1700000000, nonce="0x" + "22" * 32)

    def test_payload_shape(self):
        payload = self.plan.payload
        self.assertEqual(payload["x402Version"], 2)
        self.assertEqual(payload["accepted"]["amount"], "10000")
        self.assertEqual(payload["accepted"]["payTo"], PAY_TO)
        authorization = payload["payload"]["authorization"]
        self.assertEqual(authorization["from"], TEST_ADDRESS)
        self.assertEqual(authorization["to"], PAY_TO)
        self.assertEqual(authorization["value"], "10000")
        self.assertEqual(authorization["nonce"], "0x" + "22" * 32)
        self.assertTrue(payload["payload"]["signature"].startswith("0x"))
        self.assertEqual(len(payload["payload"]["signature"]), 132)

    def test_validity_window(self):
        self.assertEqual(self.plan.valid_after, 1700000000 - 600)
        self.assertEqual(self.plan.valid_before, 1700000000 + 300)

    def test_signature_recovers_to_payer(self):
        from biq_x402.crypto import secp256k1

        digest = bytes.fromhex(self.plan.digest[2:])
        signature = bytes.fromhex(self.plan.payload["payload"]["signature"][2:])
        self.assertEqual(secp256k1.recover_address(digest, signature), TEST_ADDRESS)

    def test_header_is_base64_of_the_payload(self):
        decoded = json.loads(base64.b64decode(self.plan.header_value))
        self.assertEqual(decoded, self.plan.payload)
        self.assertEqual(decode_payment_header(self.plan.header_value), self.plan.payload)

    def test_extra_domain_overrides(self):
        parsed = challenge([rail(name="USDC", version="2")])
        requirement = select_requirement(parsed, network="base")
        plan = build_payment(parsed, requirement, private_key=TEST_KEY, now=1700000000)
        self.assertIn("signature", plan.payload["payload"])

    def test_missing_domain_uses_known_token(self):
        parsed = challenge([rail(extra={})])
        requirement = select_requirement(parsed, network="base")
        plan = build_payment(parsed, requirement, private_key=TEST_KEY, now=1700000000)
        self.assertEqual(len(plan.header_value) > 100, True)

    def test_nonce_defaults_to_random(self):
        other = build_payment(self.parsed, self.requirement, private_key=TEST_KEY, now=1700000000)
        self.assertNotEqual(other.nonce, self.plan.nonce)

    def test_summary_has_no_secret(self):
        text = json.dumps(self.plan.summary())
        self.assertNotIn("11" * 32, text)
        self.assertIn(TEST_ADDRESS, text)

    def test_unknown_rail_cannot_be_signed(self):
        requirement = PaymentRequirement(scheme="exact", network="solana:xyz", amount="1",
                                         asset="EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",
                                         pay_to=PAY_TO, max_timeout_seconds=300)
        with self.assertRaises(UnsupportedNetwork):
            build_payment(self.parsed, requirement, private_key=TEST_KEY)


if __name__ == "__main__":
    unittest.main()

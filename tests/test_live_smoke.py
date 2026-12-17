"""Live tests against the real Blockchain IQ API.

Skipped by default. Enable with::

    python3 tests/run_tests.py --live

These tests call only **free** resources and read **402 challenges**: no payment
is signed or sent, so they cost nothing. The one exception is the handshake test
at the bottom, which sends a payment signed by a throwaway key that holds no
USDC (it cannot settle anything); it runs only with ``BIQ_LIVE_VERIFY=1``.
"""

from __future__ import annotations

import base64
import json
import os
import unittest
from datetime import datetime, timedelta, timezone

from biq_x402.client import BiqClient
from biq_x402.config import Settings
from biq_x402.payment import build_payment, describe_rails, select_requirement
from biq_x402.preflight import verify_payload
from biq_x402.spend import SpendGuard

LIVE = os.environ.get("BIQ_LIVE") == "1"
LIVE_VERIFY = os.environ.get("BIQ_LIVE_VERIFY") == "1"
TEST_KEY = int("0x" + "11" * 32, 16)


def client(with_key: bool = False) -> BiqClient:
    settings = Settings(private_key=TEST_KEY if with_key else None,
                        key_source="test" if with_key else "", timeout=20, retries=2,
                        max_spend_usd=0.05, max_price_usd=0.05,
                        ledger_path="/tmp/biq-live-test-ledger.jsonl", env={})
    return BiqClient(settings, guard=SpendGuard(cap_usd=0.05, max_price_usd=0.05,
                                                ledger_path="/tmp/biq-live-test-ledger.jsonl"))


@unittest.skipUnless(LIVE, "live tests disabled (use --live)")
class FreeEndpointTests(unittest.TestCase):
    def test_catalog(self):
        result = client().get_free("catalog")
        entries = result.data["data"]
        self.assertGreater(len(entries), 50)
        prices = {entry["id"]: entry["price"] for entry in entries}
        self.assertEqual(prices["brief"], "$0.01")
        self.assertEqual(prices["sample"], "free")

    def test_sample(self):
        result = client().get_free("sample")
        payload = result.data_payload
        self.assertEqual(payload["chain"], "btc")
        self.assertIn("asOf", payload)
        self.assertIsInstance(payload["transactions"]["value"], (int, float))

    def test_free_dashboards(self):
        listing = client().get_free("free-dashboards")
        slugs = [entry["slug"] for entry in listing.data_payload]
        self.assertIn("macro-and-rates", slugs)
        detail = client().get_free("free-dashboard", {"slug": "macro-and-rates"})
        self.assertGreater(len(detail.data_payload["panels"]), 1)
        self.assertTrue(all("panelSlug" in panel for panel in detail.data_payload["panels"]))

    def test_oracle_keys_and_log(self):
        keys = client().get_free("oracle-keys").data_payload
        self.assertEqual(keys["chainId"], 8453)
        self.assertTrue(keys["ecdsa"]["signer"].startswith("0x"))
        day = (datetime.now(timezone.utc) - timedelta(days=1)).strftime("%Y-%m-%d")
        log = client().get_free(f"oracle/log/{day}").data_payload
        self.assertEqual(log["day"], day)
        self.assertIn("root", log)
        self.assertIn("reports", log)

    def test_free_indexes(self):
        self.assertTrue(client().get_free("reports").data_payload)
        self.assertTrue(client().get_free("dispatch").data_payload)


@unittest.skipUnless(LIVE, "live tests disabled (use --live)")
class ChallengeTests(unittest.TestCase):
    PATHS = ("brief", "event-risk", "stablecoins", "oracle/price/cbBTC", "x402-market", "network/btc")

    def test_every_paid_resource_answers_with_a_v2_challenge(self):
        client_ = client()
        for path in self.PATHS:
            with self.subTest(path=path):
                probe = client_.probe(path)
                self.assertEqual(probe.status, 402)
                challenge = probe.challenge
                self.assertEqual(challenge.x402_version, 2)
                self.assertIn("eip155:8453", challenge.networks())
                base = next(item for item in challenge.accepts if item.network == "eip155:8453")
                self.assertTrue(base.amount.isdigit())
                self.assertGreater(base.price_usd, 0)
                self.assertEqual(base.symbol, "USDC")
                self.assertEqual(base.extra.get("name"), "USD Coin")
                rows = describe_rails(challenge)
                self.assertTrue(any(row["signable"] for row in rows))

    def test_payload_builds_against_the_live_challenge(self):
        client_ = client(with_key=True)
        probe = client_.probe("brief")
        requirement = select_requirement(probe.challenge, network="base")
        plan = build_payment(probe.challenge, requirement, private_key=TEST_KEY)
        decoded = json.loads(base64.b64decode(plan.header_value))
        self.assertEqual(decoded["x402Version"], 2)
        self.assertEqual(decoded["accepted"]["payTo"], requirement.pay_to)
        self.assertEqual(decoded["payload"]["authorization"]["value"], requirement.amount)
        self.assertTrue(plan.digest.startswith("0x"))
        self.assertEqual(len(plan.signature), 132)

    def test_dry_run_never_pays(self):
        client_ = client(with_key=True)
        result = client_.get("brief", dry_run=True, max_price_usd=0.01)
        self.assertFalse(result.paid)
        self.assertEqual(result.status, 402)
        self.assertIsNotNone(result.plan)


@unittest.skipUnless(LIVE and LIVE_VERIFY, "set BIQ_LIVE_VERIFY=1 to run the handshake test")
class HandshakeTests(unittest.TestCase):
    def test_unfunded_payment_is_parsed_and_refused_for_funds(self):
        """The end-to-end proof that costs nothing: a signed payload the server reads."""
        report = verify_payload(client(), "brief")
        self.assertEqual(report.verdict, "payload-accepted", report.summary())
        self.assertIn("insufficient_funds", report.reason.lower())


if __name__ == "__main__":
    unittest.main()

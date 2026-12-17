"""The replay transport and the resource registry."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from biq_x402 import resources
from biq_x402.errors import ConfigError, TransportError
from biq_x402.replay import ReplayTransport


def write_fixture(directory: Path, responses) -> Path:
    path = directory / "replay.json"
    path.write_text(json.dumps({"responses": responses}), encoding="utf-8")
    return path


class ReplayTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_prefers_the_paid_response_when_a_signature_is_sent(self):
        path = write_fixture(self.dir, [
            {"url": "https://x.test/a", "status": 200, "body": {"data": 1},
             "requires_headers": ["PAYMENT-SIGNATURE"], "headers": {"payment-response": "e30="}},
            {"url": "https://x.test/a", "status": 402, "body": {"error": "pay"}, "repeatable": True},
        ])
        transport = ReplayTransport(path)
        first = transport.get("https://x.test/a")
        self.assertEqual(first.status, 402)
        second = transport.get("https://x.test/a", headers={"PAYMENT-SIGNATURE": "abc"})
        self.assertEqual(second.status, 200)
        self.assertEqual(second.json(), {"data": 1})

    def test_one_shot_entries_are_consumed(self):
        path = write_fixture(self.dir, [{"url": "https://x.test/a", "status": 200, "body": {}}])
        transport = ReplayTransport(path)
        transport.get("https://x.test/a")
        with self.assertRaises(TransportError):
            transport.get("https://x.test/a")

    def test_unknown_url_is_an_error(self):
        path = write_fixture(self.dir, [{"url": "https://x.test/a", "status": 200}])
        with self.assertRaises(TransportError):
            ReplayTransport(path).get("https://x.test/b")

    def test_path_matching_ignores_query(self):
        path = write_fixture(self.dir, [
            {"url": "https://x.test/a", "status": 200, "match": "path", "body": {"ok": True}},
        ])
        response = ReplayTransport(path).get("https://x.test/a?days=7")
        self.assertEqual(response.json(), {"ok": True})

    def test_records_requests(self):
        path = write_fixture(self.dir, [{"url": "https://x.test/a", "status": 200, "repeatable": True}])
        transport = ReplayTransport(path)
        transport.get("https://x.test/a", headers={"PAYMENT-SIGNATURE": "x"})
        self.assertEqual(transport.requests[0]["headers"], ["payment-signature"])

    def test_bad_file(self):
        bad = self.dir / "bad.json"
        bad.write_text("not json", encoding="utf-8")
        with self.assertRaises(ConfigError):
            ReplayTransport(bad)
        with self.assertRaises(ConfigError):
            ReplayTransport(self.dir / "missing.json")


class ResourceTests(unittest.TestCase):
    def test_free_paths(self):
        for path in ("/api/x402/v1", "/api/x402/v1/sample", "/api/x402/v1/free/dashboards",
                     "/api/x402/v1/free/dashboards/macro-and-rates",
                     "/api/x402/v1/oracle/keys", "/api/x402/v1/oracle/log/2026-12-10",
                     "/api/x402/v1/reports", "/api/x402/v1/research", "/api/x402/v1/dispatch",
                     "/api/x402/v1/agent-trust/demo"):
            self.assertTrue(resources.is_free(path), path)

    def test_paid_paths(self):
        for path in ("/api/x402/v1/brief", "/api/x402/v1/event-risk",
                     "/api/x402/v1/stablecoins", "/api/x402/v1/reports/digest",
                     "/api/x402/v1/research/bitcoin", "/api/x402/v1/oracle/price/cbBTC",
                     "/api/x402/v1/network/btc", "/api/x402/v1/x402-market"):
            self.assertFalse(resources.is_free(path), path)

    def test_free_list_is_not_a_prefix_rule(self):
        self.assertTrue(resources.is_free("/api/x402/v1/reports"))
        self.assertFalse(resources.is_free("/api/x402/v1/reports/the-ripple-review"))

    def test_alias_resolution(self):
        self.assertEqual(resources.resolve("brief"), "/api/x402/v1/brief")
        self.assertEqual(resources.resolve("network/btc"), "/api/x402/v1/network/btc")
        self.assertEqual(resources.resolve("/api/x402/v1/sample"), "/api/x402/v1/sample")

    def test_path_params(self):
        path, rest = resources.apply_path_params("/api/x402/v1/network/{chain}", {"chain": "btc", "x": "1"})
        self.assertEqual(path, "/api/x402/v1/network/btc")
        self.assertEqual(rest, {"x": "1"})

    def test_unfilled_template(self):
        with self.assertRaises(ValueError):
            resources.apply_path_params("/api/x402/v1/network/{chain}", {})

    def test_known_price(self):
        self.assertEqual(resources.known_price("/api/x402/v1/brief"), "$0.01")
        self.assertEqual(resources.known_price("/api/x402/v1/network/btc"), "$0.03")


if __name__ == "__main__":
    unittest.main()

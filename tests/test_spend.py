"""The spend guard and the ledger."""

from __future__ import annotations

import json
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from biq_x402.errors import BudgetExceeded, PriceTooHigh
from biq_x402.spend import LedgerEntry, SpendGuard


class GuardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ledger = Path(self.tmp.name) / "nested" / "spend.jsonl"

    def tearDown(self):
        self.tmp.cleanup()

    def guard(self, cap=0.05, max_price=0.05, dry_run=False):
        return SpendGuard(cap_usd=cap, max_price_usd=max_price, ledger_path=self.ledger,
                          dry_run=dry_run)

    def test_price_ceiling(self):
        with self.assertRaises(PriceTooHigh):
            self.guard().check(Decimal("0.06"), "/x")

    def test_cap(self):
        guard = self.guard(cap=0.02)
        guard.check(Decimal("0.02"), "/x")
        guard.reserve(Decimal("0.02"))
        with self.assertRaises(BudgetExceeded):
            guard.check(Decimal("0.01"), "/x")

    def test_reserve_accumulates(self):
        guard = self.guard(cap=0.10)
        for _ in range(3):
            guard.check(Decimal("0.03"))
            guard.reserve(Decimal("0.03"))
        self.assertEqual(guard.session_spent, Decimal("0.09"))
        self.assertEqual(guard.session_calls, 3)
        self.assertEqual(guard.remaining_usd, Decimal("0.01"))

    def test_dry_run_spends_starve_nothing(self):
        guard = self.guard(cap=0.0, dry_run=True)
        guard.check(Decimal("9.99"), "/x")  # no exception in dry-run
        guard.reserve(Decimal("9.99"))
        self.assertEqual(guard.session_spent, Decimal("0"))

    def test_ledger_is_created_private(self):
        guard = self.guard()
        guard.record(LedgerEntry(ts="2026-12-17T00:00:00Z", path="/x", price_usd="0.01",
                                 status="settled", network="eip155:8453", payer="0x1",
                                 pay_to="0x2", transaction="0xabc"))
        self.assertTrue(self.ledger.exists())
        mode = self.ledger.stat().st_mode & 0o777
        self.assertEqual(mode & 0o077, 0, f"ledger is too open: {mode:o}")
        entry = guard.entries()[0]
        self.assertEqual(entry.transaction, "0xabc")

    def test_summary_totals(self):
        guard = self.guard()
        for price in ("0.01", "0.02"):
            guard.record(LedgerEntry(ts="2026-12-17T00:00:00Z", path="/x", price_usd=price,
                                     status="settled"))
        guard.record(LedgerEntry(ts="2026-12-17T00:00:00Z", path="/y", price_usd="0.99",
                                 status="rejected"))
        summary = guard.summary()
        self.assertEqual(summary["spent_total_usd"], "0.03")
        self.assertEqual(summary["calls_settled"], 2)

    def test_corrupt_line_is_skipped(self):
        self.ledger.parent.mkdir(parents=True)
        self.ledger.write_text('{"ts":"t","path":"/x","price_usd":"0.01","status":"settled"}\n'
                               'not json\n', encoding="utf-8")
        self.assertEqual(len(self.guard().entries()), 1)

    def test_missing_ledger(self):
        self.assertEqual(self.guard().entries(), [])
        self.assertEqual(self.guard().summary()["calls_settled"], 0)

    def test_unwritable_ledger_does_not_raise(self):
        guard = SpendGuard(cap_usd=1, ledger_path="/proc/definitely/not/writable.jsonl")
        guard.record(LedgerEntry(ts="t", path="/x", price_usd="0.01", status="settled"))
        self.assertEqual(guard.entries(), [])


class EntryTests(unittest.TestCase):
    def test_json_round_trip(self):
        entry = LedgerEntry(ts="2026-12-17T00:00:00Z", path="/x", price_usd="0.01", status="settled",
                            network="eip155:8453", payer="0x1", pay_to="0x2", transaction="0x3")
        parsed = json.loads(entry.to_json())
        self.assertEqual(parsed["path"], "/x")
        self.assertEqual(set(parsed), set(LedgerEntry.__dataclass_fields__))

    def test_no_secrets_in_ledger_fields(self):
        fields = set(LedgerEntry.__dataclass_fields__)
        for forbidden in ("private_key", "signature", "header", "nonce"):
            self.assertNotIn(forbidden, fields)


if __name__ == "__main__":
    unittest.main()

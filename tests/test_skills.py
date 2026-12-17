"""Every skill, end to end, against a recorded session (no network, no spend).

Each paid path is exercised through `BIQ_REPLAY`: the real 402 challenge captured
from Blockchain IQ, a body in the shape the catalog publishes, and a settlement
report. The free modes are exercised too, because those are what a run without a
wallet uses.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = Path(__file__).resolve().parent / "fixtures"
SKILLS = ROOT / "skills"

TEST_KEY = "0x" + "11" * 32  # documented test key, no funds

SCRIPTS = {
    "market_brief": SKILLS / "biq-market-brief" / "scripts" / "market_brief.py",
    "event_radar": SKILLS / "biq-event-radar" / "scripts" / "event_radar.py",
    "chain_pulse": SKILLS / "biq-chain-pulse" / "scripts" / "chain_pulse.py",
    "stablecoin_watch": SKILLS / "biq-stablecoin-watch" / "scripts" / "stablecoin_watch.py",
    "oracle_verify": SKILLS / "biq-oracle-verify" / "scripts" / "oracle_verify.py",
}


class SkillCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ledger = Path(self.tmp.name) / "spend.jsonl"

    def tearDown(self):
        self.tmp.cleanup()

    def run_skill(self, name, args, *, fixture=None, key=TEST_KEY, extra_env=None, expect=0):
        env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": self.tmp.name,
            "PYTHONPATH": str(ROOT),
            "BIQ_LEDGER_PATH": str(self.ledger),
            "BIQ_KEY_FILE": "",
            "BIQ_NETWORK": "base",
        }
        if key:
            env["BIQ_PRIVATE_KEY"] = key
        if fixture:
            env["BIQ_REPLAY"] = str(FIXTURES / fixture)
        if extra_env:
            env.update(extra_env)
        process = subprocess.run(
            [sys.executable, str(SCRIPTS[name])] + args,
            cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(process.returncode, expect,
                         f"{name} {args} exited {process.returncode}\nSTDOUT:\n{process.stdout}\n"
                         f"STDERR:\n{process.stderr}")
        return process

    def ledger_entries(self):
        if not self.ledger.exists():
            return []
        return [json.loads(line) for line in self.ledger.read_text().splitlines() if line.strip()]


class MarketBriefTests(SkillCase):
    def test_paid_report(self):
        process = self.run_skill("market_brief", [], fixture="brief.json")
        self.assertIn("risk posture: RISK-OFF", process.stdout)
        self.assertIn("| BTC", process.stdout)
        self.assertIn("FOMC rate decision", process.stdout)
        self.assertIn("tx `0x", process.stdout)
        self.assertIn("not investment advice", process.stdout)
        entries = self.ledger_entries()
        self.assertEqual(entries[0]["status"], "settled")
        self.assertEqual(entries[0]["path"], "/api/x402/v1/brief")
        self.assertEqual(entries[0]["price_usd"], "0.01")

    def test_json_output(self):
        process = self.run_skill("market_brief", ["--json"], fixture="brief.json")
        document = json.loads(process.stdout)
        self.assertEqual(document["mode"], "paid")
        self.assertEqual(len(document["coins"]), 4)
        self.assertIn("risk_posture", document)
        self.assertTrue(document["source"]["transaction"].startswith("0x"))

    def test_free_mode_needs_no_key(self):
        process = self.run_skill("market_brief", ["--free-only"], fixture="brief.json", key=None)
        self.assertIn("Market context without a paid call", process.stdout)
        self.assertIn("Bitcoin network activity", process.stdout)
        self.assertEqual(self.ledger_entries(), [])

    def test_price_ceiling(self):
        process = self.run_skill("market_brief", ["--max-price-usd", "0.001"],
                                 fixture="brief.json", expect=1)
        self.assertIn("brief failed", process.stderr)
        self.assertEqual(self.ledger_entries(), [])


class EventRadarTests(SkillCase):
    def test_paid_report_has_windows(self):
        process = self.run_skill("event_radar", [], fixture="event_radar.json")
        self.assertIn("Event radar", process.stdout)
        self.assertIn("exposure windows", process.stdout)
        self.assertIn("no new market orders 08:00-09:00 ET", process.stdout)
        self.assertIn("all day", process.stdout)  # the untimed crypto event
        self.assertEqual(self.ledger_entries()[0]["price_usd"], "0.05")

    def test_free_mode(self):
        process = self.run_skill("event_radar", ["--free-only"], fixture="event_radar.json", key=None)
        self.assertIn("Macro backdrop", process.stdout)
        self.assertIn("No payment was made", process.stdout)

    def test_day_bounds(self):
        process = self.run_skill("event_radar", ["--days", "200"], fixture="event_radar.json", expect=2)
        self.assertIn("--days", process.stderr)


class ChainPulseTests(SkillCase):
    def test_single_chain(self):
        process = self.run_skill("chain_pulse", ["--chains", "btc"], fixture="chain_pulse.json")
        self.assertIn("heat", process.stdout)
        self.assertIn("Busiest tokens", process.stdout)
        self.assertIn("Fees", process.stdout)

    def test_budget_skips_the_second_chain(self):
        process = self.run_skill("chain_pulse", ["--chains", "btc,eth"], fixture="chain_pulse.json")
        self.assertIn("skipped", process.stdout)
        self.assertIn("eth", process.stdout)
        self.assertEqual(len(self.ledger_entries()), 1)

    def test_free_mode(self):
        process = self.run_skill("chain_pulse", ["--free-only"], fixture="chain_pulse.json", key=None)
        self.assertIn("Bitcoin network activity", process.stdout)


class StablecoinTests(SkillCase):
    def test_snapshot_grades(self):
        process = self.run_skill("stablecoin_watch", [], fixture="stablecoin_watch.json")
        self.assertIn("CRITICAL", process.stdout)
        self.assertIn("the contract is paused", process.stdout)
        self.assertIn("blacklistings in 30 days", process.stdout)

    def test_events_adds_a_second_paid_call(self):
        process = self.run_skill("stablecoin_watch", ["--events"], fixture="stablecoin_watch.json")
        self.assertIn("control events since", process.stdout)
        self.assertIn("Blacklisted", process.stdout)
        paths = [entry["path"] for entry in self.ledger_entries()]
        self.assertIn("/api/x402/v1/stablecoins", paths)
        self.assertIn("/api/x402/v1/stablecoins/events", paths)

    def test_free_mode(self):
        process = self.run_skill("stablecoin_watch", ["--free-only"],
                                 fixture="stablecoin_watch.json", key=None)
        self.assertIn("peg status", process.stdout)


class OracleTests(SkillCase):
    def test_verified_report(self):
        process = self.run_skill("oracle_verify", ["--symbol", "cbBTC", "--now", "1797540000"],
                                 fixture="oracle_verify.json")
        self.assertIn("VERIFIED", process.stdout)
        self.assertIn("EIP-712 signature recovery", process.stdout)
        self.assertIn("published in the free daily log", process.stdout)
        self.assertEqual(self.ledger_entries()[0]["path"], "/api/x402/v1/oracle/price/cbBTC")

    def test_json_verdict(self):
        process = self.run_skill("oracle_verify", ["--symbol", "cbBTC", "--now", "1797540000", "--json"],
                                 fixture="oracle_verify.json")
        document = json.loads(process.stdout)
        self.assertEqual(document["verdict"], "VERIFIED")
        self.assertTrue(all(check["status"] in ("PASS", "NOTE", "FAIL") for check in document["checks"]))

    def test_stale_report_fails_the_window(self):
        process = self.run_skill("oracle_verify",
                                 ["--symbol", "cbBTC", "--now", "1797700000"],
                                 fixture="oracle_verify.json", expect=3)
        self.assertIn("FAILED", process.stdout)
        self.assertIn("inside validity window", process.stdout)

    def test_free_mode(self):
        process = self.run_skill("oracle_verify", ["--free-only", "--day", "2026-12-17"],
                                 fixture="oracle_verify.json", key=None)
        self.assertIn("free transparency data", process.stdout)
        self.assertIn("log root", process.stdout)


SKILL_DIRS = {
    "biq-market-brief": "market_brief",
    "biq-event-radar": "event_radar",
    "biq-chain-pulse": "chain_pulse",
    "biq-stablecoin-watch": "stablecoin_watch",
    "biq-oracle-verify": "oracle_verify",
}


class PackagingTests(unittest.TestCase):
    def test_every_skill_has_skill_md_and_catalog(self):
        for name in SKILL_DIRS:
            folder = SKILLS / name
            self.assertTrue((folder / "SKILL.md").exists(), name)
            self.assertTrue((folder / "catalog.json").exists(), name)
            document = json.loads((folder / "catalog.json").read_text(encoding="utf-8"))
            self.assertEqual(document["slug"], name)
            self.assertEqual(document["schemaVersion"], 1)
            self.assertTrue(document["install"]["command"])
            front = (folder / "SKILL.md").read_text(encoding="utf-8").split("---")[1]
            self.assertIn(f"name: {name}", front)
            self.assertIn("description:", front)

    def test_at_least_three_skills(self):
        self.assertGreaterEqual(len(SCRIPTS), 3)

    def test_skills_are_executable(self):
        for path in SCRIPTS.values():
            self.assertTrue(path.exists(), path)


if __name__ == "__main__":
    unittest.main()

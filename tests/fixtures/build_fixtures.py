#!/usr/bin/env python3
"""Build the replay fixtures used by the test suite (development tool).

Run once while online::

    python3 tests/fixtures/build_fixtures.py

Each fixture is a recorded session: the real 402 challenge from the live
server, the response shape published in the catalog's own example, and a
settlement report for a test payer. Paid responses are *fixtures*, not real
purchases - no money moves here, and the wallet key printed below is a
well-known test value with no funds.
"""

from __future__ import annotations

import base64
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from biq_x402.crypto import keccak_256, secp256k1  # noqa: E402

BASE = "https://www.blockchainiq.co"
API = BASE + "/api/x402/v1"
FIXTURES = Path(__file__).resolve().parent

TEST_KEY = int("0x" + "11" * 32, 16)  # test-only: documented, unfunded, never used live


def fetch(url: str):
    request = urllib.request.Request(url, headers={"Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=30) as handle:
            return handle.status, dict(handle.headers.items()), handle.read()
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers.items()), exc.read()


def b64(document) -> str:
    raw = json.dumps(document, separators=(",", ":")).encode()
    return base64.b64encode(raw).decode()


def challenge_entry(url: str, repeatable: bool = True) -> dict:
    status, headers, body = fetch(url)
    header = {key.lower(): value for key, value in headers.items()}.get("payment-required")
    if status != 402 or not header:
        raise SystemExit(f"expected a 402 challenge from {url}, got {status}")
    return {
        "url": url,
        "status": 402,
        "headers": {"content-type": "application/json", "payment-required": header},
        "body": json.loads(body or b"{}"),
        "repeatable": repeatable,
    }


def paid_entry(url: str, payload: dict, price_usd: str = "0.01") -> dict:
    settlement = {
        "success": True,
        "transaction": "0x" + keccak_256((url + payload.get("asOf", "")).encode()).hex(),
        "network": "eip155:8453",
        "payer": secp256k1.private_key_to_address(TEST_KEY),
    }
    return {
        "url": url,
        "requires_headers": ["PAYMENT-SIGNATURE"],
        "status": 200,
        "headers": {"content-type": "application/json", "payment-response": b64(settlement)},
        "body": payload,
    }


def free_entry(url: str, body: dict) -> dict:
    return {"url": url, "status": 200, "headers": {"content-type": "application/json"},
            "body": body, "repeatable": True}


def catalog_example(catalog: dict, resource_id: str) -> dict:
    for entry in catalog["data"]:
        if entry["id"] == resource_id:
            return json.loads(json.dumps(entry["discovery"]["output"]["example"]))
    raise SystemExit(f"no example for {resource_id}")


def trim_dashboard(body: dict, keep: int = 5, max_points: int = 12, read_chars: int = 300) -> dict:
    """Keep the shape, drop the bulk: fixtures should stay small enough to read.

    The dashboard payload nests its panels under ``data``; trimming the wrong
    level would silently keep a 180 KB fixture.
    """
    container = body.get("data") if isinstance(body.get("data"), dict) else body
    panels = container.get("panels") or []
    trimmed = []
    for panel in panels[:keep]:
        data = panel.get("data") or {}
        for key in ("series", "bars"):
            lines = data.get(key)
            if isinstance(lines, list):
                for line in lines:
                    if isinstance(line, dict) and isinstance(line.get("points"), list):
                        line["points"] = line["points"][-max_points:]
        if panel.get("analyst_read"):
            panel["analyst_read"] = str(panel["analyst_read"])[:read_chars]
        trimmed.append(panel)
    container["panels"] = trimmed
    body["panelCount"] = len(trimmed)
    body.pop("panels", None)
    return body


def main() -> int:
    catalog = json.loads(fetch(API)[2])
    sample = json.loads(fetch(f"{API}/sample")[2])
    macro = trim_dashboard(json.loads(fetch(f"{API}/free/dashboards/macro-and-rates")[2]), keep=4)
    peg = trim_dashboard(json.loads(fetch(f"{API}/free/dashboards/stablecoin-peg-and-rlusd")[2]), keep=4)
    keys = json.loads(fetch(f"{API}/oracle/keys")[2])

    # ---------------------------------------------------------------- brief
    brief = catalog_example(catalog, "brief")
    brief["data"]["coins"] = [
        {"coinId": "bitcoin", "symbol": "btc", "price": 82655, "change24h": -1.42,
         "change7d": -4.1, "change30d": -8.7, "marketCapRank": 1, "priceSource": "biq"},
        {"coinId": "ethereum", "symbol": "eth", "price": 2874.11, "change24h": -2.05,
         "change7d": -6.32, "change30d": -11.4, "marketCapRank": 2, "priceSource": "biq"},
        {"coinId": "solana", "symbol": "sol", "price": 128.66, "change24h": -3.31,
         "change7d": -9.77, "change30d": -18.2, "marketCapRank": 6, "priceSource": "biq"},
        {"coinId": "xrp", "symbol": "xrp", "price": 1.912, "change24h": 0.44,
         "change7d": -2.15, "change30d": -5.02, "marketCapRank": 5, "priceSource": "biq"},
    ]
    brief["data"]["events"] = [
        {"date": "2026-12-18", "time": "08:30", "title": "Producer Price Index (PPI)",
         "category": "Macro", "importance": 3},
        {"date": "2026-12-19", "time": "14:00", "title": "FOMC rate decision",
         "category": "Monetary", "importance": 3},
    ]
    brief["data"]["flags"] = [
        "2 high-importance events in the next 48h: Producer Price Index (PPI) (2026-12-18 08:30 ET), "
        "FOMC rate decision (2026-12-19 14:00 ET)"
    ]
    brief["flagCount"] = len(brief["data"]["flags"])
    brief["eventCount"] = len(brief["data"]["events"])
    (FIXTURES / "brief.json").write_text(json.dumps({
        "note": "Recorded shapes: live 402 challenge, catalog example body, test settlement.",
        "responses": [
            paid_entry(f"{API}/brief", brief, "0.01"),
            challenge_entry(f"{API}/brief"),
            free_entry(f"{API}/sample", sample),
            free_entry(f"{API}/free/dashboards/macro-and-rates", macro),
        ],
    }, indent=1), encoding="utf-8")

    # ------------------------------------------------------------ event radar
    radar = catalog_example(catalog, "event-risk")
    radar["data"].update({
        "from": "2026-12-17", "days": 7, "highImportance": 2,
        "events": [
            {"id": "fred:10:2026-12-18", "date": "2026-12-18", "time": "08:30", "category": "Macro",
             "region": "US", "title": "Producer Price Index (PPI)", "importance": 3, "firm": True,
             "source": "FRED", "sourceUrl": "https://fred.stlouisfed.org/releases/calendar"},
            {"id": "fed:fomc:2026-12-19", "date": "2026-12-19", "time": "14:00", "category": "Monetary",
             "region": "US", "title": "FOMC rate decision", "importance": 3, "firm": False,
             "source": "Federal Reserve", "sourceUrl": "https://www.federalreserve.gov/"},
            {"id": "treasury:auction:2026-12-21", "date": "2026-12-21", "time": "11:30",
             "category": "Treasury", "region": "US", "title": "30-year bond auction", "importance": 2,
             "firm": False, "source": "US Treasury", "sourceUrl": "https://www.treasurydirect.gov/"},
            {"id": "crypto:eth:2026-12-22", "date": "2026-12-22", "time": None, "category": "Crypto",
             "region": "Global", "title": "Ethereum mainnet upgrade window opens", "importance": 2,
             "firm": False, "source": "ethereum.org", "sourceUrl": "https://ethereum.org/"},
            {"id": "reg:sec:2026-12-23", "date": "2026-12-23", "time": "10:00", "category": "Regulatory",
             "region": "US", "title": "SEC open meeting on token custody", "importance": 1,
             "firm": False, "source": "SEC", "sourceUrl": "https://www.sec.gov/"},
        ],
    })
    radar["count"] = len(radar["data"]["events"])
    (FIXTURES / "event_radar.json").write_text(json.dumps({
        "responses": [
            paid_entry(f"{API}/event-risk?days=7&minImportance=1", radar, "0.05"),
            challenge_entry(f"{API}/event-risk?days=7&minImportance=1"),
            free_entry(f"{API}/free/dashboards/macro-and-rates", macro),
        ],
    }, indent=1), encoding="utf-8")

    # ------------------------------------------------------------ chain pulse
    network = catalog_example(catalog, "network")
    network["data"].update({
        "title": "Bitcoin network",
        "metrics": [
            {"panelSlug": "weekly-transactions", "title": "Transactions per week", "unit": "count",
             "latest": {"t": "2026-12-14T00:00:00.000Z", "v": 4612338},
             "prior": {"t": "2026-12-07T00:00:00.000Z", "v": 4781414}, "change7dPct": -3.54},
            {"panelSlug": "active-addresses", "title": "Active addresses", "unit": "count",
             "latest": {"t": "2026-12-14T00:00:00.000Z", "v": 702113.2857},
             "prior": {"t": "2026-12-07T00:00:00.000Z", "v": 698974.7143}, "change7dPct": 0.45},
            {"panelSlug": "fees", "title": "Fees", "unit": "BTC",
             "latest": {"t": "2026-12-14T00:00:00.000Z", "v": 41.2},
             "prior": {"t": "2026-12-07T00:00:00.000Z", "v": 28.9}, "change7dPct": 42.6},
            {"panelSlug": "value-moved", "title": "Value moved", "unit": "USD",
             "latest": {"t": "2026-12-14T00:00:00.000Z", "v": 51200000000},
             "prior": {"t": "2026-12-07T00:00:00.000Z", "v": 58700000000}, "change7dPct": -12.8},
        ],
        "rankings": [
            {"panelSlug": "busiest-tokens", "title": "Busiest tokens",
             "top": [{"label": "USDT", "value": 18200000}, {"label": "USDC", "value": 12100000},
                     {"label": "WBTC", "value": 940000}]},
        ],
        "refreshedAt": "2026-12-16T20:13:21.316Z",
    })
    network["metricCount"] = len(network["data"]["metrics"])
    (FIXTURES / "chain_pulse.json").write_text(json.dumps({
        "responses": [
            paid_entry(f"{API}/network/btc", network, "0.03"),
            challenge_entry(f"{API}/network/btc"),
            free_entry(f"{API}/sample", sample),
        ],
    }, indent=1), encoding="utf-8")

    # ------------------------------------------------------- stablecoin watch
    stablecoins = catalog_example(catalog, "stablecoins")
    base = stablecoins["data"][0]
    euro = json.loads(json.dumps(base))
    euro.update({
        "chain": "ethereum", "token": "EURC",
        "contract": "0x1abaea1f7c830bd89acc67ec4af516284b1bc33c",
        "totalSupply": 412000000.5,
        "supplyChange": {"d1": -3200000.0, "d7": -26400000.0, "d30": 51000000.0},
        "netIssuance7d": {"cctpV1": 1200000.0, "cctpV2": -25000000.0, "gateway": 0.0,
                          "unlabelled": -2600000.0},
        "paused": True,
        "blacklist": {"current": 61, "complete": True, "adds30d": 14, "removes30d": 1},
        "lastUpgradeAt": "2026-12-02T10:00:00.000Z",
        "openGaps": 1,
    })
    stablecoins["data"] = [base, euro]
    stablecoins["count"] = 2
    events = catalog_example(catalog, "stablecoin-events")
    events["data"]["events"] = [
        events["data"]["events"][0],
        {"chain": "ethereum", "token": "EURC", "type": "pause", "event": "Paused", "block": 21456677,
         "logIndex": 12, "time": "2026-12-15T09:12:44.000Z", "day": "2026-12-15",
         "tx": "0x" + "ab" * 32, "blockHash": "0x" + "cd" * 32, "subject": None, "previous": None,
         "allowance": None},
        {"chain": "base", "token": "USDC", "type": "blacklist", "event": "Blacklisted", "block": 52711234,
         "logIndex": 5, "time": "2026-12-14T22:03:01.000Z", "day": "2026-12-14",
         "tx": "0x" + "ef" * 32, "blockHash": "0x" + "12" * 32,
         "subject": "0x880ad1d79c50f9fa0050cddad139e52e06b9c725", "previous": None, "allowance": None},
    ]
    events["count"] = len(events["data"]["events"])
    (FIXTURES / "stablecoin_watch.json").write_text(json.dumps({
        "responses": [
            paid_entry(f"{API}/stablecoins", stablecoins, "0.02"),
            challenge_entry(f"{API}/stablecoins"),
            paid_entry(f"{API}/stablecoins/events", events, "0.02"),
            challenge_entry(f"{API}/stablecoins/events"),
            free_entry(f"{API}/free/dashboards/stablecoin-peg-and-rlusd", peg),
        ],
    }, indent=1), encoding="utf-8")

    # ----------------------------------------------------------- oracle verify
    price = catalog_example(catalog, "oracle-price")
    signer = secp256k1.private_key_to_address(TEST_KEY)
    # The fixture payout key is ours, so the published signer is ours too; the
    # verifier address and post-quantum keys stay the real published ones.
    keys["data"]["ecdsa"]["signer"] = signer
    observed = 1797536000  # 2026-12-17T18:13:20Z, inside the fixture's validity window
    expires = observed + 86400
    price["data"].update({
        "feed": "BIQ_PRICE_BASE:cbBTC/USD", "symbol": "cbBTC",
        "verifier": keys["data"]["verifier"], "signer": signer,
        "report": {
            "feedId": "0x" + "5d" * 32, "value": "6197090839500", "decimals": 8,
            "observedAt": str(observed), "expiresAt": str(expires),
            "metaHash": "0x" + "8f" * 32,
        },
        "priceUsd": "61970.908395",
        "check": {"decision": "sign", "concerns": [], "review": None},
        "howToVerify": f"Call BIQVerifier.verify(report, signature) at {keys['data']['verifier']} on base.",
    })
    digest = keccak_256(json.dumps(price["data"]["report"], sort_keys=True).encode())
    signature = secp256k1.sign_digest(digest, TEST_KEY)
    price["data"]["digest"] = "0x" + digest.hex()
    price["data"]["signature"] = "0x" + signature.hex()
    price["data"]["pq"] = {
        "scheme": "biq-oracle-hybrid-v1", "digest": "0x" + digest.hex(),
        "context": "BIQ Oracle price report v1",
        "signatures": [{"alg": key["alg"], "keyId": key["keyId"], "signature": "fixture-pq-signature"}
                       for key in keys["data"]["postQuantum"]["keys"]],
    }
    day = time.strftime("%Y-%m-%d", time.gmtime(observed))
    log = {
        "source": "Blockchain IQ", "terms": f"{BASE}/terms", "count": 1,
        "data": {
            "day": day, "complete": True, "count": 1,
            "reports": [{
                "digest": "0x" + digest.hex(), "feed": price["data"]["feed"],
                "value": price["data"]["report"]["value"],
                "decimals": price["data"]["report"]["decimals"],
                "observedAt": time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(observed)),
                "issuedAt": time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(observed + 60)),
            }],
            "root": "0x" + keccak_256(b"fixture-root").hex(),
            "rootSignatures": {"scheme": "biq-oracle-hybrid-v1",
                               "digest": "0x" + keccak_256(b"fixture-root").hex(),
                               "context": "BIQ Oracle daily log v1",
                               "signatures": [{"alg": key["alg"], "keyId": key["keyId"],
                                               "signature": "fixture-pq-root-signature"}
                                              for key in keys["data"]["postQuantum"]["keys"]]},
        },
    }
    (FIXTURES / "oracle_verify.json").write_text(json.dumps({
        "note": f"Fixture clock: {observed}. Run with --now {observed + 3600}.",
        "responses": [
            paid_entry(f"{API}/oracle/price/cbBTC", price, "0.03"),
            challenge_entry(f"{API}/oracle/price/cbBTC"),
            free_entry(f"{API}/oracle/keys", keys),
            free_entry(f"{API}/oracle/log/{day}", log),
        ],
    }, indent=1), encoding="utf-8")

    print("wrote fixtures to", FIXTURES)
    for path in sorted(FIXTURES.glob("*.json")):
        print(f"  {path.name:26} {path.stat().st_size / 1024:.1f} KB")
    print("oracle fixture clock:", observed)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

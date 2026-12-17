#!/usr/bin/env python3
"""BIQ oracle verify — check a signed price before anything relies on it.

Buys one signed price report (``/oracle/price/{symbol}``, $0.03) and checks it
against the free half of the oracle: ``/oracle/keys`` (who is allowed to sign)
and ``/oracle/log/{day}`` (every report that was signed that day). ``--free-only``
reads only those free endpoints and spends nothing.

What is checked locally, with no node and no dependency:

1. the EIP-712 signature recovers to the published ECDSA signer address;
2. ``value / 10**decimals`` equals the quoted ``priceUsd``;
3. the report is inside its validity window;
4. the signing decision was ``sign`` with no concerns;
5. the report's digest is published in the free daily log for that day;
6. the post-quantum co-signature names a key the oracle publishes.

The post-quantum half (ML-DSA-65, SLH-DSA) is checked for presence and key id
only; verifying those signatures needs a PQ library that this package will not
pull in.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from decimal import Decimal, InvalidOperation
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from biq_x402 import BiqClient, X402Error, load_settings  # noqa: E402
from biq_x402 import briefing as B  # noqa: E402
from biq_x402.crypto import secp256k1  # noqa: E402

PASS, FAIL, NOTE = "PASS", "FAIL", "NOTE"


def _check(step, status, detail) -> dict:
    return {"step": step, "status": status, "detail": detail}


def _hex32(value) -> bytes:
    text = str(value or "")
    if text.startswith("0x"):
        text = text[2:]
    if len(text) != 64:
        raise ValueError("not a 32-byte hex digest")
    return bytes.fromhex(text)


def _unix(value) -> int:
    if value is None:
        raise ValueError("missing timestamp")
    text = str(value)
    if text.isdigit():
        return int(text)
    parsed = B.parse_time(text)
    if parsed is None:
        raise ValueError(f"unreadable timestamp {value!r}")
    return int(parsed.timestamp())


def verify(report_payload, keys_payload, log_payload, *, now=None) -> list:
    checks = []
    now = now or int(dt.datetime.now(dt.timezone.utc).timestamp())
    payload = report_payload or {}
    keys = keys_payload or {}

    # 1. keys agree with the report
    published_signer = ((keys.get("ecdsa") or {}).get("signer") or "")
    if published_signer and payload.get("signer"):
        same = published_signer.lower() == str(payload["signer"]).lower()
        checks.append(_check("signer matches published key", PASS if same else FAIL,
                             f"report {payload.get('signer')} vs keys {published_signer}"))
    else:
        checks.append(_check("signer matches published key", NOTE, "signer missing on one side"))
    if keys.get("verifier") and payload.get("verifier"):
        same = str(keys["verifier"]).lower() == str(payload["verifier"]).lower()
        checks.append(_check("verifier contract matches", PASS if same else FAIL,
                             f"{payload.get('verifier')} on chain {payload.get('chainId')}"))
    if keys.get("chainId") and payload.get("chainId"):
        same = int(keys["chainId"]) == int(payload["chainId"])
        checks.append(_check("chain id matches", PASS if same else FAIL,
                             f"{payload.get('network')} / {payload.get('chainId')}"))

    # 2. signature recovers to the signer
    try:
        digest = _hex32(payload.get("digest"))
        signature = str(payload.get("signature") or "")
        sig_bytes = bytes.fromhex(signature[2:] if signature.startswith("0x") else signature)
        recovered = secp256k1.recover_address(digest, sig_bytes)
        expected = published_signer or str(payload.get("signer") or "")
        ok = bool(expected) and recovered.lower() == expected.lower()
        checks.append(_check("EIP-712 signature recovery", PASS if ok else FAIL,
                             f"recovered {recovered} (expected {expected or 'unknown'}), "
                             f"digest {payload.get('digest')}"))
    except (ValueError, TypeError) as exc:
        checks.append(_check("EIP-712 signature recovery", FAIL, f"could not verify: {exc}"))

    # 3. value scaling
    report = payload.get("report") or {}
    try:
        decimals = int(report.get("decimals"))
        scaled = Decimal(str(report.get("value"))) / (Decimal(10) ** decimals)
        quoted = Decimal(str(payload.get("priceUsd")))
        diff = abs(scaled - quoted) / (quoted if quoted else Decimal(1))
        checks.append(_check("value / 10^decimals equals priceUsd", PASS if diff < Decimal("0.000001") else FAIL,
                             f"{scaled} vs {quoted} (relative diff {diff:.8f})"))
    except (InvalidOperation, TypeError, ValueError) as exc:
        checks.append(_check("value / 10^decimals equals priceUsd", FAIL, f"unreadable numbers: {exc}"))

    # 4. validity window
    try:
        observed = _unix(report.get("observedAt"))
        expires = _unix(report.get("expiresAt"))
        in_window = observed <= now <= expires
        checks.append(_check("inside validity window", PASS if in_window else FAIL,
                             f"observed {dt.datetime.fromtimestamp(observed, dt.timezone.utc).isoformat()}, "
                             f"expires {dt.datetime.fromtimestamp(expires, dt.timezone.utc).isoformat()}, "
                             f"now {dt.datetime.fromtimestamp(now, dt.timezone.utc).isoformat()}"))
    except (ValueError, TypeError) as exc:
        checks.append(_check("inside validity window", FAIL, f"unreadable timestamps: {exc}"))

    # 5. the oracle's own decision
    decision = (payload.get("check") or {}).get("decision")
    concerns = (payload.get("check") or {}).get("concerns") or []
    if decision is None:
        checks.append(_check("oracle signed deliberately", NOTE, "no check block in the report"))
    else:
        checks.append(_check("oracle signed deliberately", PASS if decision == "sign" and not concerns else FAIL,
                             f"decision={decision}, concerns={concerns}"))

    # 6. free daily log inclusion
    if log_payload is None:
        checks.append(_check("published in the free daily log", NOTE, "log not fetched"))
    else:
        reports = log_payload.get("reports") or []
        digest_text = str(payload.get("digest") or "").lower()
        match = next((item for item in reports if str(item.get("digest", "")).lower() == digest_text), None)
        if match:
            same_value = str(match.get("value")) == str(report.get("value"))
            same_feed = str(match.get("feed")) == str(payload.get("feed"))
            checks.append(_check("published in the free daily log",
                                 PASS if same_value and same_feed else FAIL,
                                 f"day {log_payload.get('day')}, {len(reports)} report(s), "
                                 f"complete={log_payload.get('complete')}, value match={same_value}"))
        else:
            checks.append(_check("published in the free daily log", NOTE,
                                 f"digest not found in {log_payload.get('day')} "
                                 f"({len(reports)} report(s), complete={log_payload.get('complete')})"))

    # 7. post-quantum co-signature presence
    pq = payload.get("pq")
    if not pq:
        checks.append(_check("post-quantum co-signature", NOTE, "pq block absent"))
    else:
        published = {key.get("keyId"): key.get("alg")
                     for key in ((keys.get("postQuantum") or {}).get("keys") or [])}
        ids = [sig.get("keyId") for sig in (pq.get("signatures") or [])]
        known = [key_id for key_id in ids if key_id in published]
        same_digest = str(pq.get("digest", "")).lower() == str(payload.get("digest", "")).lower()
        status = PASS if known and same_digest else NOTE
        checks.append(_check("post-quantum co-signature", status,
                             f"algs {[published.get(i) for i in ids]}, same digest={same_digest}, "
                             "presence checked only (ML-DSA/SLH-DSA not verified locally)"))
    return checks


def verdict_of(checks) -> str:
    if any(check["status"] == FAIL for check in checks):
        return "FAILED"
    if any(check["status"] == NOTE for check in checks):
        return "PARTIAL"
    return "VERIFIED"


def render(payload, checks, result=None, log_payload=None, keys_payload=None) -> str:
    report = (payload or {}).get("report") or {}
    price = payload.get("priceUsd")
    lines = [f"# Signed oracle check — {payload.get('symbol')} {'VERIFIED' if verdict_of(checks) == 'VERIFIED' else verdict_of(checks)}", ""]
    lines.append(B.kv([
        ("price", f"{price} ({payload.get('feed')})"),
        ("value/decimals", f"{report.get('value')} / {report.get('decimals')}"),
        ("network", f"{payload.get('network')} chain {payload.get('chainId')}"),
        ("verifier", payload.get("verifier")),
        ("signer", payload.get("signer")),
        ("digest", payload.get("digest")),
    ]))
    lines.append("")
    lines.append("## checks")
    lines.append(B.table(["check", "status", "detail"],
                         [[check["step"], check["status"], str(check["detail"])[:110]] for check in checks]))
    lines.append("")
    failures = [check for check in checks if check["status"] == FAIL]
    if failures:
        lines.append("## what failed")
        for check in failures:
            lines.append(f"- {check['step']}: {check['detail']}")
        lines.append("")
    lines.append("## verdict")
    lines.append(f"**{verdict_of(checks)}** — "
                 + ("every local check passed; the price is what Blockchain IQ signed."
                    if verdict_of(checks) == "VERIFIED" else
                    "some checks could not be completed locally; read the notes before relying on this price."
                    if verdict_of(checks) == "PARTIAL" else
                    "at least one check failed; do not use this price."))
    if payload.get("howToVerify"):
        lines.append(f"\nOn chain: {payload['howToVerify']}")
    if payload.get("meta"):
        lines.append(f"\nReport meta: `{str(payload.get('meta'))[:400]}`")
    lines.append("")
    lines.append(B.provenance(result) if result is not None else
                 "> Free resources only: `/api/x402/v1/oracle/keys`, `/api/x402/v1/oracle/log/{day}`.")
    return "\n".join(lines)


def render_free(keys_payload, log_payload, day) -> str:
    reports = (log_payload or {}).get("reports") or []
    lines = [f"# BIQ signed oracle — free transparency data ({day})", ""]
    lines.append(B.kv([
        ("verifier", (keys_payload or {}).get("verifier")),
        ("ECDSA signer", ((keys_payload or {}).get("ecdsa") or {}).get("signer")),
        ("PQ keys", ", ".join(f"{key.get('alg')} {key.get('keyId')}"
                              for key in (((keys_payload or {}).get("postQuantum") or {}).get("keys") or []))),
        ("reports that day", f"{len(reports)} (complete={((log_payload or {}).get('complete'))})"),
        ("log root", (log_payload or {}).get("root")),
    ]))
    lines.append("")
    if reports:
        lines.append(B.table(["digest", "feed", "value", "decimals", "observedAt", "issuedAt"],
                             [[str(item.get("digest"))[:18] + "…", item.get("feed"), item.get("value"),
                               item.get("decimals"), str(item.get("observedAt"))[:19],
                               str(item.get("issuedAt"))[:19]] for item in reports[:15]]))
        lines.append("")
    lines.append("_The log publishes each report's digest and a post-quantum signed root, so anyone "
                 "can check what was and was not signed. Verifying a specific price needs the paid "
                 "report ($0.03 at `/oracle/price/{symbol}`), which carries the ECDSA signature._")
    lines.append("")
    lines.append("> Free resources only: `/api/x402/v1/oracle/keys` and `/api/x402/v1/oracle/log/{day}`. "
                 "No payment was made.")
    lines.append(f"> {B.DISCLAIMER}")
    return "\n".join(lines)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Verify a Blockchain IQ signed oracle price ($0.03)")
    parser.add_argument("--symbol", default="cbBTC", help="Base token symbol, e.g. cbBTC or WETH")
    parser.add_argument("--free-only", action="store_true", help="keys and daily log only, no spend")
    parser.add_argument("--day", default="", help="log day for --free-only (YYYY-MM-DD)")
    parser.add_argument("--now", default="", help="override the clock (unix seconds) when replaying a report")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--max-price-usd", type=float, default=0.03)
    parser.add_argument("--out", default="")
    args = parser.parse_args(argv)

    client = BiqClient(load_settings())
    try:
        keys = client.get_free("oracle-keys")
    except X402Error as exc:
        print(f"oracle keys failed: {exc}", file=sys.stderr)
        return 1
    keys_payload = keys.data_payload or {}

    if args.free_only:
        day = args.day or (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=1)).strftime("%Y-%m-%d")
        try:
            log = client.get_free(f"oracle/log/{day}")
        except X402Error as exc:
            print(f"oracle log failed: {exc}", file=sys.stderr)
            return 1
        B.emit(render_free(keys_payload, log.data_payload, day),
               {"mode": "free", "keys": keys_payload, "log": log.data_payload}, args.json)
        return 0

    try:
        price = client.get(f"oracle/price/{args.symbol}", max_price_usd=args.max_price_usd)
    except X402Error as exc:
        print(f"signed price failed: {exc}", file=sys.stderr)
        return 1
    payload = price.data_payload or {}

    log_payload = None
    try:
        observed = _unix((payload.get("report") or {}).get("observedAt"))
        day = dt.datetime.fromtimestamp(observed, dt.timezone.utc).strftime("%Y-%m-%d")
        log = client.get_free(f"oracle/log/{day}")
        log_payload = log.data_payload
    except (X402Error, ValueError) as exc:
        print(f"note: daily log unavailable ({exc}); inclusion check skipped", file=sys.stderr)

    checks = verify(payload, keys_payload, log_payload,
                    now=int(args.now) if str(args.now).strip() else None)
    if args.out:
        Path(args.out).write_text(json.dumps({"payload": price.data, "keys": keys.data,
                                              "log": log_payload, "checks": checks},
                                             indent=2, ensure_ascii=False), encoding="utf-8")
    document = {"mode": "paid", "verdict": verdict_of(checks), "checks": checks,
                "price": payload.get("priceUsd"), "feed": payload.get("feed"),
                "digest": payload.get("digest"), "source": price.summary()}
    B.emit(render(payload, checks, price, log_payload, keys_payload), document, args.json)
    return 0 if verdict_of(checks) != "FAILED" else 3


if __name__ == "__main__":
    raise SystemExit(main())

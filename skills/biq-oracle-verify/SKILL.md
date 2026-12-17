---
name: biq-oracle-verify
description: Buy one Blockchain IQ signed oracle price ($0.03) and verify it before anything relies on it - the EIP-712 signature is recovered locally to the published signer, the value is checked against its decimals, the report's validity window is enforced, and the digest is matched against the free daily log that publishes every report Blockchain IQ signed. Use whenever a price must be provable rather than trusted, for example before a contract call, a settlement, or a price quoted to someone else.
tags: [crypto, oracle, x402, verification, eip712, security]
version: 1
visibility: private
metadata:
  clawdbot:
    emoji: "🔐"
    homepage: "https://www.blockchainiq.co/api/x402/v1"
    requires:
      bins: [python3]
      packages: []
---

# BIQ oracle verify

A price you can check beats a price you have to trust. Blockchain IQ signs each
oracle report with EIP-712 and publishes the signer and a daily log for free;
this skill spends $0.03 on the report and then does the checking locally, with no
node and no extra dependency.

## What it buys

| Resource | Path | Price |
| --- | --- | --- |
| Signed price report | `/api/x402/v1/oracle/price/{symbol}` | **$0.03** |
| Public keys (signer, verifier, PQ keys) | `/api/x402/v1/oracle/keys` | free |
| Daily log of every signed report | `/api/x402/v1/oracle/log/{YYYY-MM-DD}` | free |

An unpriced, stale or thinly-supported value is never signed and never charged;
a 503 means the same and costs nothing.

## When to use it

- A price will be quoted to someone, stored, or fed into a contract or settlement.
- "Is this price really from Blockchain IQ?", "can you prove it?"
- An agent loop that needs to detect a stale or unverifiable feed before acting.

Do not use it for a casual "what is ETH worth" - use `biq-market-brief` ($0.01, four
coins at once) and save this for the case where provenance matters.

## Run it

```bash
python3 skills/biq-oracle-verify/scripts/oracle_verify.py --symbol cbBTC      # $0.03
python3 skills/biq-oracle-verify/scripts/oracle_verify.py --symbol WETH --json
python3 skills/biq-oracle-verify/scripts/oracle_verify.py --free-only --day 2026-12-10
```

`--free-only` reads the keys and a day's log and spends nothing: it shows what
was signed, by whom, and the log root - the transparency half of the oracle.

With `BIQ_REPLAY` set, `--now <unix seconds>` overrides the clock so a recorded
report can be re-verified later.

## The checks, and what each proves

| Check | PASS means |
| --- | --- |
| signer matches published key | the report names the signer that `/oracle/keys` publishes |
| verifier contract matches | the `BIQVerifier` address and chain are the published ones |
| chain id matches | the report was meant for this network |
| EIP-712 signature recovery | the 65-byte signature recovers to that signer from `digest` |
| value / 10^decimals equals priceUsd | the quoted price is exactly the signed integer |
| inside validity window | `observedAt <= now <= expiresAt` |
| oracle signed deliberately | the signer's own `check.decision` was `sign`, with no concerns |
| published in the free daily log | the digest appears in that day's log, with the same value and feed |
| post-quantum co-signature | a published ML-DSA-65 / SLH-DSA key signed the same digest (presence only) |

Verdict: **VERIFIED** (all pass), **PARTIAL** (something could not be checked,
e.g. the log day is incomplete), **FAILED** (a check contradicts the report - do
not use the price; exit code 3).

The post-quantum signatures are checked for presence and key id only: verifying
ML-DSA-65 or SLH-DSA would pull in a PQ library, and this package deliberately
ships nothing that is not in the standard library.

## Cost and limits

- $0.03 per report (one paid call). Caps: `--max-price-usd` (0.03) and
  `BIQ_MAX_SPEND_USD`.
- Free checks are unlimited: the keys and the log never cost anything.

## Failure handling

- Log unavailable: the inclusion check becomes a NOTE (verdict PARTIAL), not a FAIL.
- Signature does not recover: FAIL, and the recovered address is printed next to
  the expected one so the mismatch is visible.
- 503 from the oracle: no report, no charge; the message says so.

## Files

- `scripts/oracle_verify.py` - the skill (checks, verdict, rendering)
- `references/verification.md` - the EIP-712 digest, the log inclusion rule and the
  on-chain path
- `catalog.json`, `logo.svg` - Bankr catalog metadata

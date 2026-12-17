---
name: biq-stablecoin-watch
description: Watch Circle's USDC and EURC over x402 - supply, 1/7/30-day change, net issuance by verified minter class, mint and burn counts, the paused flag, blacklist changes, control-role holders and the last control event ($0.02), plus the control-event feed on request ($0.02) - and grade each token-chain as normal, elevated or critical with the reasons listed. Use before holding, pricing, lending against or bridging a stablecoin, or when someone asks whether USDC supply is shrinking, whether a contract was paused, or who was blacklisted.
tags: [crypto, stablecoins, usdc, eurc, x402, risk]
version: 1
visibility: private
metadata:
  clawdbot:
    emoji: "🪙"
    homepage: "https://www.blockchainiq.co/api/x402/v1"
    requires:
      bins: [python3]
      packages: []
---

# BIQ stablecoin watch

A peg rarely breaks first. Supply changes, blacklistings, a paused contract and a
minter change move first - and Blockchain IQ reads all of them straight from
Circle's contracts. This skill buys that snapshot, grades it, and names the
reasons.

## What it buys

| Resource | Path | Price |
| --- | --- | --- |
| USDC/EURC snapshot (Ethereum, Base, Arbitrum) | `/api/x402/v1/stablecoins` | **$0.02** |
| Control events (optional, `--events`) | `/api/x402/v1/stablecoins/events` | **$0.02** |
| Stablecoin peg dashboard | `/api/x402/v1/free/dashboards/stablecoin-peg-and-rlusd` | free |

## When to use it

- Before holding, bridging, lending against or pricing a stablecoin.
- "Is USDC supply shrinking?", "was any contract paused?", "who got blacklisted?"
- A treasury or payments agent that needs a supply sanity check before moving size.

The peg itself across 34 stablecoins is on the free dashboard - this skill starts
there in `--free-only` mode.

## Run it

```bash
python3 skills/biq-stablecoin-watch/scripts/stablecoin_watch.py              # $0.02
python3 skills/biq-stablecoin-watch/scripts/stablecoin_watch.py --events     # $0.04
python3 skills/biq-stablecoin-watch/scripts/stablecoin_watch.py --events --since 2026-12-01 --chain base
python3 skills/biq-stablecoin-watch/scripts/stablecoin_watch.py --free-only  # free peg dashboard
```

## What you get back

1. Worst severity today, with counts per grade.
2. A table per token-chain: supply, 1d/7d/30d change, paused, blacklist additions
   in 30 days, grade.
3. Per token: as-of day and block, supply, 7d net issuance split into CCTP v1,
   CCTP v2, Gateway and unlabelled, mint/burn counts, blacklist totals, last
   control event - then every reason behind the grade.
4. With `--events`: the control events in range (blacklist, pause, minter, role,
   upgrade) with block, time, transaction and subject address.
5. The grading rules, printed.

### Grading rules

```
critical : the contract is paused
elevated : |7d supply change| >= 5% of supply, or >= 10 blacklistings in 30 days
noted    : implementation upgraded in the last 30 days, missing history days,
           or more than half of 7d net issuance from unlabelled minters
normal   : none of the above
```

Unlabelled issuance is not an accusation: it means minters that are not Circle's
published CCTP or Gateway addresses.

## Cost and limits

- $0.02 without events, $0.04 with. Default cap `BIQ_MAX_SPEND_USD` is 0.05, which
  covers both; a third call would be refused by the guard rather than silently made.
- A 503 means the newest complete day is more than 36 hours old; Blockchain IQ does
  not charge a 503 and neither does this skill.

## Failure handling

- Events feed fails: the snapshot report still prints, with the events error noted.
- Paused/blacklist data incomplete: `blacklist.complete: false` is surfaced as a note.
- Payment rejected: the reason is printed and nothing is retried.

## Files

- `scripts/stablecoin_watch.py` - the skill
- `references/control-events.md` - event types, what each one means, and the thresholds
- `catalog.json`, `logo.svg` - Bankr catalog metadata

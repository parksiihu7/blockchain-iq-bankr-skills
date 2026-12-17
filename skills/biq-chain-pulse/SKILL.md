---
name: biq-chain-pulse
description: Buy one blockchain's activity snapshot over x402 ($0.03 per chain) and turn it into a heat reading - transactions, active addresses or senders, fees, value moved and the busiest tokens with 7-day change and Blockchain IQ's analyst read per metric. Use when someone asks whether a chain is heating up or cooling down, why fees moved, or which chain deserves attention this week; spends within the run's cap and lists any chain it had to skip.
tags: [crypto, onchain, x402, analytics, base]
version: 1
visibility: private
metadata:
  clawdbot:
    emoji: "🔥"
    homepage: "https://www.blockchainiq.co/api/x402/v1"
    requires:
      bins: [python3]
      packages: []
---

# BIQ chain pulse

One chain's dashboard in one call: every activity metric with its 7-day change,
the busiest-token rankings, and the analyst's read for the metric you care about.
The skill adds a heat score and respects a spending cap across several chains.

## What it buys

| Resource | Path | Price |
| --- | --- | --- |
| One network snapshot (21 chains) | `/api/x402/v1/network/{chain}` | **$0.03** per chain |
| Bitcoin network sample | `/api/x402/v1/sample` | free |

`{chain}` accepts a dashboard slug (`bitcoin-network`, `xrp-ledger`, ...) or a
symbol (`btc`, `eth`, `sol`, ...). Price history is not included: Blockchain IQ
does not resell the price panel.

## When to use it

- "Is Ethereum activity picking up?", "why did fees spike?", "which chain is busiest?"
- A weekly on-chain check before choosing which chain to look at more closely.
- Following a chain that a position is exposed to.

For all 21 chains at once, the catalog sells `/networks` for $0.10 - cheaper than
four single calls; this skill sticks to single chains so a run cannot surprise
you with a $0.10 bill.

## Run it

```bash
python3 skills/biq-chain-pulse/scripts/chain_pulse.py                 # BTC only, $0.03
python3 skills/biq-chain-pulse/scripts/chain_pulse.py --chains btc,eth,sol --max-spend-usd 0.09
python3 skills/biq-chain-pulse/scripts/chain_pulse.py --free-only     # free sample, $0
python3 skills/biq-chain-pulse/scripts/chain_pulse.py --chains btc --json
```

`--chains` is a comma-separated list. The run buys chains in order while the cap
allows, then lists the rest as **skipped** with the reason - it never partially
spends and hides it.

## What you get back

1. A comparison table (when more than one chain was bought): chain, heat label,
   score, metric count.
2. Any skipped chain with the reason and the flag that would cover it.
3. Per chain: title, refresh time, heat label, a metric table (latest value, unit,
   7d change, as-of date), the two biggest movers with the analyst's read, and the
   top-5 busiest tokens.
4. The heat rule, printed.

### The heat score

```
values = 7d change of each activity metric, each clipped to ±25%, divided by 25
score  = mean(values), fees excluded
label  = heating up (> 0.15) | cooling (< -0.15) | steady otherwise
```

Fees are excluded on purpose: a fee spike follows congestion and would
double-count a burst that transactions already show.

## Cost and limits

- $0.03 per chain; the default cap is `BIQ_MAX_SPEND_USD` (0.05), so a bare run
  buys one chain. Raise it for multi-chain runs deliberately.
- `--max-price-usd` (default 0.03) refuses any single call priced higher.

## Failure handling

- Cap reached: the chain is skipped with the remaining budget, exit code 0.
- 503 on one chain: that chain is listed in `skipped` with the error; others continue.
- Payment rejected: the reason is printed; that chain is skipped, exit code 0 with
  the rest of the report intact.

## Files

- `scripts/chain_pulse.py` - the skill
- `references/metrics.md` - the metric families per chain and how to read a 7-day change
- `catalog.json`, `logo.svg` - Bankr catalog metadata

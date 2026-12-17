---
name: biq-market-brief
description: Open a trading, portfolio or research loop with Blockchain IQ's $0.01 x402 market brief - BTC, ETH, SOL and XRP prices with 24h/7d/30d moves, the next 48 hours of macro and crypto events, and the server's risk flags - rendered as a desk note with a risk-posture line. Use when someone asks what the market is doing, wants an opening or morning brief, or needs one cheap verified call before deciding anything else. Runs with no payment at all via --free-only.
tags: [crypto, market-data, x402, briefing, trading, base]
version: 1
visibility: private
metadata:
  clawdbot:
    emoji: "📈"
    homepage: "https://www.blockchainiq.co/api/x402/v1"
    requires:
      bins: [python3]
      packages: []
---

# BIQ market brief

One paid call to Blockchain IQ's x402 API, turned into a desk note: prices,
moves, the next 48 hours of scheduled events, and a risk posture this skill
computes and explains.

## What it buys

| Resource | Path | Price |
| --- | --- | --- |
| Market brief | `/api/x402/v1/brief` | **$0.01** USDC (Base, Polygon or Solana rail; this skill signs Base) |
| Free sample | `/api/x402/v1/sample` | free |
| Macro and Rates dashboard | `/api/x402/v1/free/dashboards/macro-and-rates` | free |

The free two are fetched first, so a paid call is only made when the caller
actually wants the priced brief. Nothing is bought twice: `--free-only` never
signs anything.

## When to use it

- "What is the market doing?", "give me an opening brief", "how did BTC do this week".
- The first step of any trading, portfolio or research loop: it is the cheapest
  parameter-free call in the catalog and returns everything a loop needs to decide
  what (if anything) to buy next.
- Before a scheduled macro release, to see what is on the tape in the next 48h.

Do **not** use it for: whole-market cap/dominance (not included), long histories
(use `/node-history/*`), or anything needing a per-chain breakdown (use
`biq-chain-pulse`).

## Run it

From the repository root:

```bash
python3 skills/biq-market-brief/scripts/market_brief.py            # paid, $0.01
python3 skills/biq-market-brief/scripts/market_brief.py --free-only  # free, no key needed
python3 skills/biq-market-brief/scripts/market_brief.py --json      # machine-readable
python3 skills/biq-market-brief/scripts/market_brief.py --max-price-usd 0.01 --out brief.json
```

The paid run needs `BIQ_PRIVATE_KEY` (or `BIQ_KEY_FILE`) for a Base wallet that
holds USDC, set in the environment or in `.env` at the repository root. Free
runs need no key at all.

## What you get back

Markdown, in this order:

1. `risk posture: RISK-OFF|NEUTRAL|RISK-ON` with the score and the rule that produced it
   (`0.7 x weighted 24h move + 0.3 x (-high-importance events in 48h)`, clipped).
2. A table: coin, price, 24h, 7d, 30d, market-cap rank.
3. The next 48 hours of events, with importance.
4. The server's own risk flags, quoted.
5. Two reading notes (weakest/strongest, headline-risk handling).
6. A provenance footer: path, price, transaction hash, disclaimer.

`--json` returns the same facts as `risk_posture`, `coins`, `events`, `flags` and
`source.transaction`.

## Cost and limits

- One paid call per run: $0.01.
- Refuses anything above `--max-price-usd` (default 0.01) and stops at
  `BIQ_MAX_SPEND_USD` (default 0.05 per run).
- Every attempt lands in the ledger (`.biq-spend.jsonl`): `biq ledger` shows totals.

## Failure handling

| What happened | What the skill does |
| --- | --- |
| HTTP 402 with a readable challenge | selects the Base rail, signs EIP-3009, retries once |
| payment refused (`insufficient_funds`) | prints the reason, exits 1, spends nothing |
| HTTP 503 | says the brief has no current data and that a 503 is not charged |
| no wallet key | refuses before signing, suggests `--free-only` |
| price above the ceiling | refuses with both numbers, no call made |

## Files

- `scripts/market_brief.py` - the skill (argparse, rendering, risk score)
- `references/brief-fields.md` - every field the API returns and how to read it
- `catalog.json`, `logo.svg` - Bankr catalog metadata

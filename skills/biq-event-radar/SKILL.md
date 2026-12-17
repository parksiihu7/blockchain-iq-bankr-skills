---
name: biq-event-radar
description: Buy Blockchain IQ's scheduled-event calendar over x402 ($0.05) and turn it into an operational radar - the next N days of CPI, jobs, FOMC/ECB/BoJ decisions, Treasury auctions and dated crypto or regulatory milestones, ranked by importance, with the windows where an agent or trader should stop opening positions. Use when someone asks what is coming up on the macro or crypto calendar, whether it is safe to trade this week, or when to schedule an action around a data release.
tags: [crypto, macro, calendar, x402, risk, trading]
version: 1
visibility: private
metadata:
  clawdbot:
    emoji: "🗓️"
    homepage: "https://www.blockchainiq.co/api/x402/v1"
    requires:
      bins: [python3]
      packages: []
---

# BIQ event radar

Scheduled events are the one part of market risk you can see in advance. This
skill buys that calendar once, ranks it, and turns each importance-3 item into a
concrete window an agent can obey.

## What it buys

| Resource | Path | Price |
| --- | --- | --- |
| Event risk (1-90 days, filterable) | `/api/x402/v1/event-risk?days=7&minImportance=1` | **$0.05** |
| Macro and Rates dashboard (backdrop) | `/api/x402/v1/free/dashboards/macro-and-rates` | free |

`--days` and `--min-importance` narrow the paid call; both are query parameters
of the same $0.05 resource, so a narrower window costs the same but returns less
to reason about.

## When to use it

- "What is on the calendar this week?", "is there anything dangerous before I enter?"
- Planning around a release: "should I place this order now or after CPI?"
- A trading or treasury agent that must not open leverage into a headline.

Related but different: `biq-market-brief` ($0.01) already contains the next 48
hours inside a market snapshot. Use this skill when the calendar *is* the answer,
or when the horizon is longer than 48 hours.

## Run it

```bash
python3 skills/biq-event-radar/scripts/event_radar.py                    # 7 days, $0.05
python3 skills/biq-event-radar/scripts/event_radar.py --days 30 --min-importance 2
python3 skills/biq-event-radar/scripts/event_radar.py --free-only        # backdrop only, $0
python3 skills/biq-event-radar/scripts/event_radar.py --json --out radar.json
```

Needs `BIQ_PRIVATE_KEY` for the paid run; `--free-only` needs nothing.

## What you get back

1. Counts: events, importance-3 count, by category.
2. The macro backdrop from the free dashboard (policy rate, inflation, 10-year,
   unemployment) so the events arrive with context.
3. A calendar sorted by importance then date: date, time (ET), importance,
   category, region, event.
4. One line per category explaining what that category usually moves.
5. **Exposure windows**: for every importance 2-3 event, `T-30min .. T+30min` and an
   instruction - `no new market orders` for importance 3, `prefer limit orders`
   for importance 2; undated-time items become all-day warnings.
6. An agent instruction block, plus the reference clock so ET can be converted.

## Cost and limits

- $0.05 per run (one call). Cap: `BIQ_MAX_SPEND_USD` (default 0.05) and
  `--max-price-usd` (default 0.05).
- The blackout width is a constant at the top of the script (`BLACKOUT_MINUTES = 30`);
  change it there if your risk policy differs.

## Failure handling

- 503: the calendar is stale; the script says so and keeps the free backdrop.
- Rejected payment: prints the server's reason (e.g. `insufficient_funds`), exits 1.
- Unknown time format: the event becomes an all-day warning instead of being dropped.

## Files

- `scripts/event_radar.py` - the skill
- `references/event-categories.md` - what each category has historically moved, and
  how the blackout rules are derived
- `catalog.json`, `logo.svg` - Bankr catalog metadata

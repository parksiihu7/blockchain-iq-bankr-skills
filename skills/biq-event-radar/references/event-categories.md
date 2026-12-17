# Event categories and the blackout rules

Source: `GET /api/x402/v1/event-risk` ($0.05), fields per event: `id`, `date`,
`time` (US Eastern `HH:MM` or `null`), `category`, `region`, `title`,
`importance` (1-3), `firm`, `source`, `sourceUrl`.

## Categories in the feed

| Category | Examples | What it typically moves | Why the skill treats it as exposure |
| --- | --- | --- | --- |
| `Macro` | CPI, PPI, payrolls, GDP, PCE, retail sales, jobless claims | front-end yields, the dollar, then crypto beta | a surprise re-prices rate expectations within minutes of 08:30 ET |
| `Monetary` | FOMC, ECB, BoJ decisions and minutes | the whole curve and the funding basis | the decision is binary and scheduled; moves are large and immediate |
| `Treasury` | coupon auctions, settlement | short-term liquidity, repo, the long end | a weak auction drains risk appetite for the session |
| `Regulatory` | SEC meetings, rule deadlines, court dates | specific tokens and venues, unevenly | headline risk is name-specific, not market-wide |
| `Crypto` | upgrades, halvings, unlock windows, fork dates | the affected chain's tokens | usually known in advance, so positioning builds before the date |

`firm: true` means the time is a published schedule rather than a customary
slot; treat `firm: false` timings as approximate and widen the window.

## Blackout rules used by this skill

```
importance 3 and a time  -> no new market orders from T-30m to T+30m; cancel stale resting orders
importance 2 and a time  -> prefer limit orders from T-30m to T+30m
importance 2-3, no time  -> all-day caution (no new leverage)
importance 1             -> listed, no window
```

Rationale: the first minute of a scheduled release is where slippage and
liquidation cascades cluster; a 30-minute band either side is a deliberately
crude, cheap rule that a human or an agent can follow without a model.

Adjust `BLACKOUT_MINUTES` in `scripts/event_radar.py` if your policy differs,
and keep the instruction text in sync with it so the report cannot tell a reader
one thing and an agent another.

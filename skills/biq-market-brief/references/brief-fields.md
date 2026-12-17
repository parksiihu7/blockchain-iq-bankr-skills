# The brief payload, field by field

Source: `GET /api/x402/v1/brief` ($0.01). The response wraps the payload in
`data`, and adds `flagCount` and `eventCount` at the top level.

```json
{
  "source": "Blockchain IQ",
  "disclaimer": "Market data and analysis, not investment advice.",
  "flagCount": 1,
  "eventCount": 1,
  "data": {
    "asOf": "2026-10-10T07:10:24.000Z",
    "coins": [ { "coinId": "bitcoin", "symbol": "btc", "price": 82655,
                 "change24h": 0.21, "change7d": -4.1, "change30d": -8.7,
                 "marketCapRank": 1, "priceSource": "biq" } ],
    "events": [ { "date": "2026-10-10", "time": "08:30",
                  "title": "Producer Price Index (PPI)", "category": "Macro",
                  "importance": 3 } ],
    "flags": [ "1 high-importance event in the next 48h: Producer Price Index (PPI) (2026-10-10 08:30 ET)" ]
  }
}
```

| Field | Meaning | Watch out for |
| --- | --- | --- |
| `asOf` | when the figures were computed | not the clock time of your call |
| `coins[].price` | Blockchain IQ's own price (`priceSource: "biq"`) | a figure the API does not have yet is `null`, never `0` |
| `coins[].change24h/7d/30d` | percent moves against BIQ price 24h/7d/30d earlier | `null` on a young listing |
| `coins[].marketCapRank` | rank by BIQ Market Cap | `null` when the supply read is missing |
| `events[].time` | **US Eastern**, `HH:MM`, or `null` for an all-day item | convert before automating |
| `events[].importance` | 1 low, 2 medium, 3 high | the flags are built from this |
| `flags[]` | server-generated sentences | quote them as the server's words, not as analysis |

## The risk posture in this skill

```
weighted = 0.40*BTC + 0.30*ETH + 0.20*SOL + 0.10*XRP   (24h %, weights of coins present)
move     = clip(weighted / 5%, -1, +1)
events   = -clip(count(importance == 3 in 48h) / 2, 0, 1)
score    = 0.7*move + 0.3*events
label    = RISK-ON if score > 0.15, RISK-OFF if score < -0.15, else NEUTRAL
```

It is a summary of the data in front of you, not a forecast and not investment
advice. The rule is printed with the number so a reader can disagree with it.

# Network metrics, and how to read a 7-day change

Source: `GET /api/x402/v1/network/{chain}` ($0.03). Each response carries
`metrics[]` (`panelSlug`, `title`, `unit`, `latest{t,v}`, `prior{t,v}`,
`change7dPct`), `rankings[]` (ranked tables such as busiest tokens or transaction
mix), `analystReads` keyed by `panelSlug`, and `refreshedAt`.

## Metric families by chain type

| Chain family | Typical metrics | Read it as |
| --- | --- | --- |
| Bitcoin | transactions per week, active addresses, fees (BTC), value moved, blocks | addresses = distinct holders appearing; one holder can be many addresses |
| EVM L1/L2 (Ethereum, Base, Arbitrum, Polygon, BNB, Avalanche) | transactions, active senders, fees, new accounts, value moved, blocks | senders, not addresses: L2s rotate addresses cheaply |
| Solana | transactions (with vote share), active accounts, fees (SOL), priority fees | transaction counts include vote transactions; look for the non-vote basis in `unit`/`basis` |
| XRP Ledger, Stellar, Tezos, Aptos, TON, NEAR | payments or transfers, active accounts, fees | "active accounts" on account-model chains is the closest to users |
| Cardano | transactions, fees (ADA), active stake, governance | see `/cardano/*` for epoch and governance detail |
| Provenance | transfers, fees, value moved | a tokenised-RWA chain: value moved matters more than counts |

## Reading a 7-day change

1. **Level before change.** A 40% rise on 300 transactions is noise; on 4.6M it is a regime change.
   The report shows both for that reason.
2. **Fees move second.** Fees follow congestion: a fee spike with flat
   transactions is usually spam or an inscription burst, not adoption.
3. **Value moved is denominated in USD.** A price drop lowers it without any activity change:
   compare it against the price move in `biq-market-brief` before calling it a decline.
4. **Rankings are a share, not a level.** Busiest tokens show what the chain is being
   used for; a sudden entrant often explains a transaction spike.
5. **`refreshedAt` is when the dashboard was rebuilt**, not when the block happened;
   `latest.t` is the period end. Always date a claim with `latest.t`.

## Heat score in this skill

```
values = change7dPct for each activity metric, fees excluded, each clipped to ±25%
score  = mean(values) / 25        -> -1 .. +1
label  = heating up (>0.15) | cooling (<-0.15) | steady
```

It is a screening number: it tells you which chain to open, not whether to take a
position.

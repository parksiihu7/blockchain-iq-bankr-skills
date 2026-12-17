# Control events, and what each one means

Source: `GET /api/x402/v1/stablecoins` ($0.02) and
`GET /api/x402/v1/stablecoins/events` ($0.02 per page, 500 events a page).
Every event carries `chain`, `token`, `type`, `event`, `block`, `logIndex`,
`time`, `day`, `tx`, `blockHash`, `subject`, `previous`, `allowance`.

## Types

| `type` | Example `event` | What it means | Why it matters to a holder |
| --- | --- | --- | --- |
| `blacklist` | `Blacklisted` / `Unblacklisted` | an address is frozen or released by the issuer | funds at that address cannot move; a counterparty can be frozen mid-settlement |
| `pause` | `Paused` / `Unpaused` | every transfer of the token stops | `paused: true` is a hard stop: nothing settles until it lifts |
| `minter` | `MinterConfigured`, `MinterRemoved` | a new address may mint/burn | an increase in minting power is where new supply comes from |
| `role` | `RoleGranted`, `OwnershipTransferred` | control-role holders changed | the pauser/blacklister/owner changing hands is a governance signal |
| `upgrade` | `Upgraded` | the proxy implementation changed | new code under the same address; check what it changed |

`subject` is the address the event is about; `previous` the prior value for a
configuration change; `allowance` the new mint allowance where applicable.

## The 30-day blacklist count

`blacklist.adds30d` counts additions in the last 30 days. It is a rough measure
of enforcement activity, not of wrongdoing: one designated address can appear on
several chains at once, and a single settlement freeze can look like several adds.

## Thresholds used by this skill

| Rule | Value | Why |
| --- | --- | --- |
| weekly supply move | ±5% of supply | larger than normal CCTP rebalancing between chains |
| blacklist additions | 10 in 30 days | roughly the 95th percentile of quiet months |
| upgrade recency | 30 days | new implementation code deserves a look |
| unlabelled share | > 50% of net issuance | attribution gap, not a red flag |

Change them in `scripts/stablecoin_watch.py` (`WEEKLY_MOVE_WARN`,
`BLACKLIST_WARN`, `UPGRADE_NOTE_DAYS`) if your risk policy differs; the report
prints the constants it used, so the numbers and the words cannot drift apart.

## Reconciliation

The history resource guarantees `supply change = mints - burns` for every
complete day, and leaves incomplete days out rather than showing zero. If
`openGaps > 0`, a day is missing and the 7-day change covers fewer days than it
claims - the skill notes it instead of hiding it.

# Blockchain IQ x402 skills package

Five [Bankr-format agent skills](https://docs.bankr.bot/skills/in-bankr/skill-format/) (a `SKILL.md` plus
runnable scripts each) on top of a **zero-dependency Python client for [Blockchain IQ's
x402 v2 API](https://www.blockchainiq.co/api/x402/v1)** — free analytics first, then paid
calls from **$0.01 USDC on Base**, with spend caps, a ledger, and an offline test suite.

Entry for the **Bankr skills package (minimum of 3 skills)** slot of the
[Blockchain IQ Happy Holidays Build Contest](https://www.blockchainiq.co/happy-holidays).

```
python3 tests/run_tests.py            # 136 offline tests, no network, no wallet
BIQ_LIVE_VERIFY=1 python3 tests/run_tests.py --live   # + free endpoints + one unfunded handshake
python3 bin/biq pay brief             # the $0.01 paid call (needs a funded Base wallet)
```

Nothing here needs `pip install`: the x402 client, keccak-256, secp256k1 and EIP-712 are
implemented in the standard library, so a clean clone runs on a bare `python3` 3.9+.

---

## 1. What you get

### The client — `biq_x402/`

| Piece | What it does |
| --- | --- |
| `transport.py` | GET with timeout, bounded retries (429/5xx), honest error mapping, no retry on 402 |
| `challenge.py` | parses `PAYMENT-REQUIRED` (base64 JSON, padding/case tolerant), validates every field, reads `PAYMENT-RESPONSE` settlements, and digs the refusal reason out of whichever of three places the server used |
| `payment.py` | picks a rail (Base by default), refuses an unknown token or a price over the ceiling, signs EIP-3009, **verifies its own signature before sending** |
| `crypto/` | keccak-256, secp256k1 (RFC 6979, low-s, recoverable signatures), EIP-712/EIP-3009 — cross-checked byte for byte against `eth-account` |
| `client.py` | free read → 402 → select → sign → retry once → settlement → ledger |
| `spend.py` | per-run cap, per-call ceiling, append-only JSONL ledger, private file mode |
| `preflight.py` | proves the whole handshake against the live server with a throwaway key that cannot spend |
| `replay.py` | replays a recorded session from JSON — the paid paths are testable without a wallet |
| `cli.py` | `biq catalog / free / probe / plan / pay / verify-payload / wallet / ledger / doctor / rails` |

### The skills — `skills/`

| Skill | What it answers | Paid call |
| --- | --- | --- |
| [`biq-market-brief`](skills/biq-market-brief/SKILL.md) | "What is the market doing?" — BTC/ETH/SOL/XRP prices, 24h/7d/30d moves, next 48h events, risk posture | `$0.01` `/brief` |
| [`biq-event-radar`](skills/biq-event-radar/SKILL.md) | "What is coming, and when should an agent stand down?" — ranked calendar + T±30min exposure windows | `$0.05` `/event-risk` |
| [`biq-chain-pulse`](skills/biq-chain-pulse/SKILL.md) | "Is this chain heating up?" — activity metrics with 7d change, heat score, busiest tokens | `$0.03` `/network/{chain}` |
| [`biq-stablecoin-watch`](skills/biq-stablecoin-watch/SKILL.md) | "Is this stablecoin safe to hold today?" — supply, issuance by minter class, pauses, blacklistings, control events | `$0.02` (+`$0.02` events) |
| [`biq-oracle-verify`](skills/biq-oracle-verify/SKILL.md) | "Can you prove this price?" — EIP-712 recovery, value scaling, validity window, free daily-log inclusion | `$0.03` `/oracle/price/{symbol}` |

Every skill also runs in a **`--free-only`** mode that spends nothing (free sample, free
dashboards, oracle keys and log), so an agent with no wallet still gets a useful answer.

---

## 2. Requirements

- `python3` **3.9 or newer** — no packages, no virtualenv, no build step.
- Outbound HTTPS to `www.blockchainiq.co`.
- For paid calls only: a **Base wallet holding a little USDC** (6-decimal USDC,
  `0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913`). **No ETH is needed** — payment is an
  EIP-3009 `transferWithAuthorization`, signed off-chain and broadcast by the facilitator,
  which pays the gas.

---

## 3. Quick start (costs nothing)

```bash
git clone https://github.com/parksiihu7/blockchain-iq-bankr-skills.git
cd blockchain-iq-bankr-skills

# 1. offline tests: crypto vectors, 402 parsing, payment building, skills, packaging
python3 tests/run_tests.py

# 2. a real free read from Blockchain IQ (no key, no payment)
python3 bin/biq sample

# 3. read a live 402 challenge and print the rails and prices
python3 bin/biq probe brief

# 4. the interesting one: prove the payment handshake without spending
python3 bin/biq verify-payload brief
```

Step 4 signs a real EIP-3009 authorization for the live challenge with a **throwaway key
generated in-process**, sends it once, and reads the refusal:

```
preflight /api/x402/v1/brief
price      : $0.01 USDC
rail       : eip155:8453
throwaway  : 0xCF71824AE49d0b776f26Eb7a0a557CEF9126A8e4 (holds no USDC)
server said: HTTP 402 insufficient_funds: contract call failed: unable to call contract: execution reverted
verdict    : PAYLOAD-ACCEPTED — the server decoded the payload, verified the signature and simulated
             the EIP-3009 transfer; it stopped only because the throwaway wallet holds no USDC
```

That refusal is the proof: Blockchain IQ parsed our payload, checked the signature and
amount against its own challenge, and ran the transfer simulation. The only thing missing
was a balance. Nothing can be charged to a key with no funds, and the key is never printed
or stored.

---

## 4. The paid call — Base, $0.01 USDC

```bash
cp .env.example .env
# put a Base wallet key that holds USDC into BIQ_PRIVATE_KEY (0x + 64 hex chars)
chmod 600 .env

python3 bin/biq wallet        # prints the payer address and the caps; never the key
python3 bin/biq doctor        # checks catalog, sample, 402 parsing and that your key signs
python3 bin/biq pay brief     # <-- the $0.01 paid call
```

Expected result:

```
PAID $0.01 USDC on eip155:8453
tx      : 0x...                     <- the settlement transaction (paste this into the entry email)
payer   : 0x...
price   : $0.01 USDC
{ ...the brief JSON... }
spend   : $0.01 this run of $0.05 cap; $0.01 settled all time
```

Machine-readable, with the body saved:

```bash
python3 bin/biq pay brief --json --out out/brief.json
```

Sign without sending (no money moves):

```bash
python3 bin/biq plan brief     # prints payer, payTo, validity window, digest, payload size
```

Or run the first skill instead of the raw call:

```bash
python3 skills/biq-market-brief/scripts/market_brief.py
```

---

## 5. How the x402 handshake works here

The real exchange, captured from the live API on 2026-12-17:

**1. Ask without paying.**

```http
GET /api/x402/v1/brief HTTP/2
```

```http
HTTP/2 402
content-type: application/json
payment-required: eyJ4NDAyVmVyc2lvbiI6Miw...   (base64 JSON)
```

Decoded (trimmed to the Base rail):

```json
{
  "x402Version": 2,
  "error": "Payment required",
  "resource": { "url": "https://www.blockchainiq.co/api/x402/v1/brief",
                "serviceName": "Crypto Market Brief for Agents", "mimeType": "application/json" },
  "accepts": [{
    "scheme": "exact", "network": "eip155:8453", "amount": "10000",
    "asset": "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913",
    "payTo": "0x617dA9383fbA67e86137BC4924b8b7E400fB7C9e",
    "maxTimeoutSeconds": 300, "extra": { "name": "USD Coin", "version": "2" }
  }]
}
```

`amount` is atomic units: `10000` / 10⁶ = **$0.01 USDC**. The same challenge also offers
`solana:…` and `eip155:137` (Polygon) rails; this client signs the EVM `exact` scheme and
says so plainly when only a Solana rail is on offer.

**2. Sign an EIP-3009 authorization.**

```
domain  = EIP712Domain(name="USD Coin", version="2", chainId=8453, verifyingContract=USDC)
type    = TransferWithAuthorization(address from,address to,uint256 value,
                                    uint256 validAfter,uint256 validBefore,bytes32 nonce)
digest  = keccak256(0x1901 ‖ domainSeparator ‖ structHash)
```

`validAfter = now - 600s` (clock skew), `validBefore = now + maxTimeoutSeconds`, `nonce` is
32 fresh random bytes. The signature is 65 bytes `r‖s‖v` with a low `s`.

**3. Retry once with the payload.**

```http
GET /api/x402/v1/brief HTTP/2
PAYMENT-SIGNATURE: eyJ4NDAyVmVyc2lvbiI6MiwicmVzb3VyY2UiOnsi...
```

```json
{ "x402Version": 2, "resource": {...},
  "accepted": { ...the requirement exactly as received... },
  "payload": { "signature": "0x…", "authorization": { "from": "0x…", "to": "0x…",
               "value": "10000", "validAfter": "…", "validBefore": "…", "nonce": "0x…" } } }
```

**4. Read the settlement.**

```http
HTTP/2 200
payment-response: eyJzdWNjZXNzIjp0cnVlLCJ0cmFuc2FjdGlvbiI6IjB4...
```

```json
{ "success": true, "transaction": "0x…", "network": "eip155:8453", "payer": "0x…" }
```

The transaction hash is printed and written to the ledger; that hash is what the contest
entry asks for.

**When a payment is refused**, Blockchain IQ sends a fresh 402 whose `error` field carries
the reason (`insufficient_funds: contract call failed: unable to call contract: execution
reverted` in our handshake test). The client reads all three places a reason can live — the
settlement report, the body, and that new challenge — so a refusal is never reported as a
mystery.

---

## 6. Configuration

Everything comes from the environment, with `.env` as a fallback (`.env.example` lists it all).

| Variable | Default | Meaning |
| --- | --- | --- |
| `BIQ_PRIVATE_KEY` | — | Base wallet key, `0x` + 64 hex. Needed only for paid calls |
| `BIQ_KEY_FILE` | — | Alternative: path to a file holding the key (`chmod 600`) |
| `BIQ_NETWORK` | `base` | `base`, `polygon` or `base-sepolia` |
| `BIQ_MAX_SPEND_USD` | `0.05` | Per-run cap. Paid calls stop here, they do not overspend |
| `BIQ_MAX_PRICE_USD` | `0.05` | Per-call price ceiling; a pricier challenge is refused unsigned |
| `BIQ_TIMEOUT_SECONDS` | `20` | HTTP timeout |
| `BIQ_RETRIES` | `2` | Retries for 429/5xx and transport errors (never for 402) |
| `BIQ_LEDGER_PATH` | `.biq-spend.jsonl` | Append-only ledger of attempts |
| `BIQ_BASE_URL` | `https://www.blockchainiq.co` | Override for a mirror or a mock |
| `BIQ_REPLAY` | — | Replay a recorded session from JSON instead of the network |

Secrets: the key is read into an `int`, used, and never printed, logged, put in a payload
field other than the EIP-3009 `from` address, or written to the ledger. `biq wallet` shows
the derived address and the source variable name only.

---

## 7. Commands

| Command | What it does |
| --- | --- |
| `python3 bin/biq catalog [--search q]` | the full x402 catalog (free) |
| `python3 bin/biq free sample` | any free resource |
| `python3 bin/biq probe brief` | read a 402 challenge: rails, prices, payTo, which rails this client can sign |
| `python3 bin/biq plan brief` | build and print the `PAYMENT-SIGNATURE` payload, send nothing |
| `python3 bin/biq pay brief` | pay if asked, verify settlement, print the tx hash |
| `python3 bin/biq pay brief --dry-run` | sign but do not send |
| `python3 bin/biq verify-payload brief` | zero-cost handshake proof with a throwaway key |
| `python3 bin/biq wallet` | payer address, network, token, caps (never the key) |
| `python3 bin/biq ledger` | settled calls, total spent, last entries |
| `python3 bin/biq doctor` | settings, free endpoints, 402 parsing, signing — all in one |
| `python3 bin/biq rails` | which networks and tokens this client can sign |

`python3 -m biq_x402 …` is the same CLI.

Exit codes: `0` ok, `1` error, `2` usage/refused, `3` payment rejected, `4` budget refused,
`5` transport failure (a payment may have been sent — check `biq ledger`).

---

## 8. Tests

```bash
python3 tests/run_tests.py                 # 136 tests: offline, no network, no wallet
python3 tests/run_tests.py --live          # + free endpoints and live 402 challenges
BIQ_LIVE_VERIFY=1 python3 tests/run_tests.py --live   # + one unfunded payment handshake
```

| File | Covers |
| --- | --- |
| `test_crypto.py` | keccak vectors, address derivation, RFC 6979 determinism, low-s, EIP-712 regression vector (cross-checked with `eth-account`) |
| `test_challenge.py` | the real captured header, padding/URL-safe/base64 variants, v1 rejection, missing fields, settlement, refusal reasons |
| `test_payment.py` | rail selection, unsupported rail/token, price ceiling, payload shape, validity window, self-verification |
| `test_client.py` | free reads, pay-once, dry run, refusal, 503 (not charged), retries, budget, no-key |
| `test_spend.py` | caps, ceilings, ledger append/summary, private file mode, corrupt lines |
| `test_replay.py` | replay matching, one-shot entries, resource registry, free/paid classification |
| `test_preflight.py` | refusal classification, handshake verdicts |
| `test_skills.py` | all five skills end to end against recorded sessions, plus packaging checks |
| `test_live_smoke.py` | live free endpoints, live 402 challenges, payload construction, optional handshake |

`tests/fixtures/*.json` are recorded sessions: the **real** 402 challenge from the live
server, a body in the shape the [catalog](https://www.blockchainiq.co/api/x402/v1) publishes,
and a settlement report. `python3 tests/fixtures/build_fixtures.py` rebuilds them while
online. They are what makes the paid paths testable without a funded wallet — and what a
judge can replay with `BIQ_REPLAY=tests/fixtures/brief.json`.

---

## 9. Spending safety

- **Two ceilings.** `BIQ_MAX_PRICE_USD` per call and `BIQ_MAX_SPEND_USD` per run. A call
  that would cross either is refused **before** anything is signed.
- **Free first.** Every skill fetches its free context first; `--free-only` never signs.
- **One retry, same nonce.** A replayed `PAYMENT-SIGNATURE` carries the same single-use
  nonce, so a network retry cannot pay twice — the server settles once or rejects.
- **Self-check.** `build_payment` recovers the signature and refuses to send it if it does
  not recover to our own address.
- **Receipts.** Every attempt (settled, rejected, dry-run) is appended to
  `.biq-spend.jsonl` with path, price, tx hash, payer. No key material, no signatures.
- **Never does:** touch ETH or gas, sign a Solana rail, pay an unknown token, or buy
  anything above a cap — each of those is an explicit error, not a fallback.

---

## 10. Troubleshooting

| Symptom | Cause and fix |
| --- | --- |
| `no wallet: … no wallet key is configured` | set `BIQ_PRIVATE_KEY` in `.env`, or use `--free-only` |
| `payment rejected: insufficient_funds…` | the wallet holds no USDC on the chosen rail. `python3 bin/biq wallet` shows the address; fund it with USDC on Base (no ETH needed) |
| `refused: … costs $X, above the $Y per-call limit` | raise `--max-price-usd` deliberately |
| `refused: Spend cap reached` | raise `--max-spend-usd` / `BIQ_MAX_SPEND_USD` |
| `has no current data right now (HTTP 503)` | Blockchain IQ's data is stale; **a 503 is not charged**. Retry later |
| `this client speaks x402 v2 only` | the endpoint moved to a different protocol version; check the catalog |
| `No usable payment rail for network 'base'` | the resource only offers Solana; this client signs EVM rails only |
| `the payload's validity window was refused` | your clock is off. Fix NTP; the window is `now-600s .. now+maxTimeoutSeconds` |
| `network: … may have been sent` (exit 5) | check `python3 bin/biq ledger` and the payer address on BaseScan before retrying |

---

## 11. Install into a Bankr agent

Each skill is a standard Bankr/Claude-Code skill folder (`SKILL.md` + `catalog.json` +
`scripts/`). Point the agent at the folder:

```
install the biq-market-brief skill from https://github.com/parksiihu7/blockchain-iq-bankr-skills/tree/main/skills/biq-market-brief
```

Or copy `skills/<name>/` into the agent's skills directory. The skill's scripts call the
client from this repository, so the agent needs the clone as well (the SKILL.md says so).
To publish the skills in the Bankr catalog, replace `parksiihu7` in each `catalog.json`
`install.command` and in this README.

---

## 12. Repository layout

```
blockchain-iq-bankr-skills/
├── LICENSE                     MIT
├── README.md
├── .env.example                every setting, no secrets
├── .github/workflows/tests.yml CI: offline + live free tests on 3.9 / 3.10 / 3.12
├── pyproject.toml              optional `pip install .` -> the `biq` command
├── bin/biq                     run the CLI from a clone
├── biq_x402/                   the client (standard library only)
│   ├── crypto/                 keccak256, secp256k1, EIP-712 / EIP-3009
│   ├── transport.py  challenge.py  payment.py  client.py
│   ├── spend.py  preflight.py  replay.py  resources.py  briefing.py  config.py  cli.py
├── skills/
│   ├── biq-market-brief/       SKILL.md · catalog.json · logo.svg · scripts/ · references/
│   ├── biq-event-radar/
│   ├── biq-chain-pulse/
│   ├── biq-stablecoin-watch/
│   └── biq-oracle-verify/
└── tests/
    ├── run_tests.py
    ├── test_*.py               136 offline tests + live smoke
    └── fixtures/               recorded sessions, rebuildable
```

---

## 13. Data, credit and disclaimer

Market data and analysis come from Blockchain IQ's x402 API and remain theirs; this package
is an independent client and is not affiliated with or endorsed by Blockchain IQ. Free
responses carry their own attribution lines (AWS Public Blockchain Data for the sample,
FRED/Federal Reserve/Treasury for the macro dashboard, Circle contracts for stablecoins) and
those lines are reproduced in the reports.

Market data and analysis, not investment advice.

## 14. License

MIT — see [LICENSE](LICENSE).

# How a BIQ oracle report is verified

## The report

```json
{
  "data": {
    "feed": "BIQ_PRICE_BASE:cbBTC/USD",
    "symbol": "cbBTC",
    "priceUsd": "61970.908395",
    "network": "base",
    "chainId": 8453,
    "verifier": "0x1ab62916a7978d7d700930bc9176533ce16bd330",
    "signer": "0x92AACe6225d11efCa7eCc47e247C588C8B4Ef681",
    "report": { "feedId": "0x...", "value": "6197090839500", "decimals": 8,
                "observedAt": "<unix seconds>", "expiresAt": "<unix seconds>",
                "metaHash": "0x..." },
    "signature": "0x<65 bytes>",
    "digest": "0x<32 bytes>",
    "pq": { "scheme": "biq-oracle-hybrid-v1", "digest": "0x...",
            "signatures": [ { "alg": "ML-DSA-65", "keyId": "...", "signature": "..." } ] },
    "check": { "decision": "sign", "concerns": [], "review": null },
    "howToVerify": "Call BIQVerifier.verify(report, signature) ..."
  }
}
```

`digest` is the EIP-712 hash the signer signed: the server computes it over the
`report` struct with the domain bound to the `BIQVerifier` contract on Base. That
means the digest can be checked without knowing the struct layout - recovery from
`digest` must return `signer` - which is exactly what this skill does. If a future
revision changes the digest construction, the recovery check still holds as long
as the signature is a plain 65-byte ECDSA over `digest`.

## Local checks, in order

1. `signer` in the report equals `ecdsa.signer` in `/oracle/keys`.
2. `verifier` and `chainId` equal the published ones.
3. `secp256k1.recover_address(digest, signature) == signer`.
4. `int(report.value) / 10**report.decimals == Decimal(priceUsd)` within 1e-6 relative.
5. `observedAt <= now <= expiresAt` (unix seconds, so timezone cannot bite).
6. `check.decision == "sign"` and `check.concerns` is empty.
7. `digest` appears in `/oracle/log/{UTC day of observedAt}` with the same `feed`
   and `value`, and the log is `complete`.
8. `pq.digest == digest`, and each `pq.signatures[].keyId` is published in
   `/oracle/keys` (presence only; the PQ signatures themselves are not verified here).

## The daily log

`/oracle/log/{day}` is free and lists every report signed that day
(`digest`, `feed`, `value`, `decimals`, `observedAt`, `issuedAt`) plus a `root`
over their digests and post-quantum `rootSignatures`. It is the transparency
half: a report that is absent from a complete day's log should not be trusted,
even if its signature checks out.

Root signatures are ML-DSA-65 and SLH-DSA-SHA2-128f. This package does not verify
them; it reports the algorithms and key ids so a reader knows what exists.

## On chain

`howToVerify` names the canonical path: call `BIQVerifier.verify(report, signature)`
(or `isValid`) at the `verifier` address on the named network. The local checks
here mirror that: same digest, same signer, same value scaling, same window. A
contract that has checked the signature can rely on the value; an agent that has
run these checks is in the same position without an RPC.

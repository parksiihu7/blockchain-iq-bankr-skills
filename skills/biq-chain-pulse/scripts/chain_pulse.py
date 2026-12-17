#!/usr/bin/env python3
"""BIQ chain pulse — one chain's activity in one call, and whether it is heating up.

Buys ``/network/{chain}`` ($0.03 each) for the chains you name, and spends
within the run's cap: if the cap cannot cover another chain, that chain is
listed as skipped instead of failing the run. ``--free-only`` reads the free
Bitcoin sample and spends nothing.

The heat score is this script's own arithmetic over the API's 7-day change
figures, with the rule printed next to it.
"""

from __future__ import annotations

import argparse
import json
import sys
from decimal import Decimal
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from biq_x402 import BiqClient, X402Error, load_settings  # noqa: E402
from biq_x402 import briefing as B  # noqa: E402

PRICE_PER_CHAIN = Decimal("0.03")
SYMBOLS = {
    "btc": "bitcoin-network",
    "eth": "ethereum-network",
    "sol": "solana-network",
    "xrp": "xrp-ledger",
    "arb": "arbitrum-network",
    "pol": "polygon-network",
    "avax": "avalanche-network",
    "bnb": "bnb-chain",
    "ton": "ton-network",
    "near": "near-network",
    "xlm": "stellar-network",
    "xtz": "tezos-network",
    "apt": "aptos-network",
}


def heat(metrics) -> dict:
    """Mean 7-day change across activity metrics, clipped at ±25% -> -1..1.

    Fees are excluded: fee spikes follow congestion, not adoption, and would
    double-count a burst that transactions already show.
    """
    values = []
    for metric in metrics:
        if (metric.get("panelSlug") or "") in ("fees", "fee", "avg-fee", "median-fee"):
            continue
        change = metric.get("change7dPct")
        if change is None:
            continue
        values.append(max(-25.0, min(25.0, float(change))) / 25.0)
    if not values:
        return {"score": 0.0, "label": "unknown", "n": 0, "rule": "no 7d change figures"}
    score = sum(values) / len(values)
    label = "heating up" if score > 0.15 else "cooling" if score < -0.15 else "steady"
    return {
        "score": round(score, 3),
        "label": label,
        "n": len(values),
        "rule": "mean of 7d change over activity metrics (fees excluded), each clipped at ±25%",
    }


def render_chain(result) -> list:
    payload = result.data_payload or {}
    metrics = payload.get("metrics") or []
    rankings = payload.get("rankings") or []
    reads = payload.get("analystReads") or {}
    profile = heat(metrics)

    lines = []
    lines.append(f"### {payload.get('title') or result.path} "
                 f"(`{payload.get('chain') or payload.get('dashboardSlug')}`)")
    lines.append(f"refreshed {payload.get('refreshedAt')} — "
                 f"heat **{profile['label']}** ({profile['score']:+.2f} over {profile['n']} metrics)")
    rows = []
    for metric in metrics:
        latest = metric.get("latest") or {}
        rows.append([
            str(metric.get("title") or metric.get("panelSlug")),
            B.compact(latest.get("v")),
            metric.get("unit") or "",
            B.pct(metric.get("change7dPct")),
            str(latest.get("t") or "")[:10],
        ])
    lines.append(B.table(["metric", "latest", "unit", "7d", "as of"], rows))
    lines.append("")

    movers = sorted(
        [m for m in metrics if m.get("change7dPct") is not None],
        key=lambda m: abs(float(m["change7dPct"])), reverse=True,
    )[:2]
    if movers:
        lines.append("**biggest movers**")
        for mover in movers:
            read = (reads.get(mover.get("panelSlug")) or "").strip()
            read = " ".join(read.split())
            read = read[:320] + ("…" if len(read) > 320 else "")
            lines.append(f"- {mover.get('title')}: {B.pct(mover.get('change7dPct'))} — {read or 'no analyst read'}")
        lines.append("")

    for ranking in rankings[:2]:
        top = (ranking.get("top") or [])[:5]
        if not top:
            continue
        lines.append(f"**{ranking.get('title')}**")
        lines.append(B.table(["rank", "label", "value"],
                             [[index + 1, item.get("label"), B.compact(item.get("value"))]
                              for index, item in enumerate(top)]))
        lines.append("")
    lines.append(f"_heat rule: {profile['rule']}_")
    lines.append(B.provenance(result))
    return lines


def render_free_sample(result) -> list:
    payload = result.data_payload or {}
    lines = ["### Bitcoin network activity (free sample)"]
    rows = []
    for key, label in (("transactions", "transactions"), ("activeAddresses", "active addresses"),
                       ("fees", "fees")):
        metric = payload.get(key) or {}
        rows.append([label, B.compact(metric.get("value")), metric.get("unit") or "", metric.get("basis") or ""])
    lines.append(B.table(["metric", "value", "unit", "basis"], rows))
    lines.append(f"\nday `{payload.get('asOf')}` — {payload.get('credit') or 'AWS Public Blockchain Data'}")
    lines.append("")
    lines.append("> Free resource only: `/api/x402/v1/sample`. No payment was made.")
    lines.append(f"> {B.DISCLAIMER}")
    return lines


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Blockchain IQ chain pulse ($0.03 per chain)")
    parser.add_argument("--chains", default="btc", help="comma separated symbols or dashboard slugs")
    parser.add_argument("--free-only", action="store_true", help="free Bitcoin sample only")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--max-price-usd", type=float, default=0.03)
    parser.add_argument("--max-spend-usd", type=float, default=None, help="cap for this run")
    parser.add_argument("--out", default="")
    args = parser.parse_args(argv)

    overrides = {}
    if args.max_spend_usd is not None:
        overrides["max_spend_usd"] = args.max_spend_usd
    client = BiqClient(load_settings(overrides=overrides))

    if args.free_only:
        try:
            sample = client.get_free("sample")
        except X402Error as exc:
            print(f"sample failed: {exc}", file=sys.stderr)
            return 1
        B.emit("\n".join(render_free_sample(sample)), {"mode": "free", "sample": sample.data},
               args.json)
        return 0

    chains = [item.strip() for item in args.chains.split(",") if item.strip()]
    sections = []
    skipped = []
    collected = []
    for chain in chains:
        remaining = client.guard.remaining_usd
        if remaining < PRICE_PER_CHAIN:
            skipped.append({"chain": chain, "reason": f"cap leaves ${remaining} of "
                                                      f"${client.guard.cap_usd}"})
            continue
        try:
            result = client.get(f"network/{chain}", max_price_usd=args.max_price_usd)
        except X402Error as exc:
            skipped.append({"chain": chain, "reason": str(exc)})
            continue
        sections.extend(render_chain(result))
        sections.append("")
        collected.append({"chain": chain, "data": result.data, "source": result.summary()})

    header = [f"# Chain pulse — {len(collected)} chain(s) bought", ""]
    if len(collected) > 1:
        comparison = []
        for item in collected:
            payload = item["data"].get("data") or {}
            profile = heat(payload.get("metrics") or [])
            comparison.append([payload.get("chain") or item["chain"], profile["label"],
                               f"{profile['score']:+.2f}", B.compact(len(payload.get("metrics") or []))])
        header.append(B.table(["chain", "heat", "score", "metrics"], comparison))
        header.append("")
    if skipped:
        header.append("## skipped (no budget or no data)")
        for item in skipped:
            header.append(f"- {item['chain']}: {item['reason']}")
        header.append("")
        header.append("Raise the cap with `--max-spend-usd` (or `BIQ_MAX_SPEND_USD`) to cover more chains.")
        header.append("")

    text = "\n".join(header + sections)
    document = {"mode": "paid", "chains": collected, "skipped": skipped,
                "spend": client.spend_summary()}
    if args.out:
        Path(args.out).write_text(json.dumps(document, indent=2, ensure_ascii=False), encoding="utf-8")
    B.emit(text, document, args.json)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

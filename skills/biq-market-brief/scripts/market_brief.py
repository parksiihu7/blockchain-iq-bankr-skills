#!/usr/bin/env python3
"""BIQ market brief — the $0.01 opening call, turned into a desk note.

Paid mode (default) buys exactly one call to ``/api/x402/v1/brief``: BTC, ETH,
SOL and XRP on Blockchain IQ's own price, 24h/7d/30d moves, the next 48 hours
of scheduled events and the server's risk flags. Free mode (``--free-only``)
uses only the free sample and the free macro dashboard, for a run that cannot
spend anything.

The "risk posture" line is this script's own arithmetic over the data, not
Blockchain IQ's opinion; the rule is printed with the number so it can be
argued with.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from biq_x402 import BiqClient, X402Error, load_settings  # noqa: E402
from biq_x402 import briefing as B  # noqa: E402

WEIGHTS = {"btc": 0.40, "eth": 0.30, "sol": 0.20, "xrp": 0.10}


def risk_posture(coins, events) -> dict:
    """Weighted 24h move + high-importance event density, on a -1..1 scale.

    Rule: score = 0.7 * (weighted 24h move / 5%) clipped to -1..1
                 + 0.3 * (importance-3 events in 48h, capped at 2 -> -1..0)
    Negative is risk-off, positive is risk-on.
    """
    weighted = 0.0
    total_weight = 0.0
    for coin in coins:
        symbol = str(coin.get("symbol", "")).lower()
        weight = WEIGHTS.get(symbol)
        if weight is None or coin.get("change24h") is None:
            continue
        weighted += weight * float(coin["change24h"])
        total_weight += weight
    if total_weight:
        weighted /= total_weight
    move_component = B.clamp(weighted / 5.0, -1.0, 1.0)

    high_events = [e for e in events if int(e.get("importance") or 0) >= 3]
    event_component = -B.clamp(len(high_events) / 2.0, 0.0, 1.0)
    score = 0.7 * move_component + 0.3 * event_component
    label = "risk-on" if score > 0.15 else "risk-off" if score < -0.15 else "neutral"
    return {
        "score": round(score, 3),
        "label": label,
        "weighted_24h": round(weighted, 2),
        "high_importance_events_48h": len(high_events),
        "rule": "0.7 x (weighted 24h move / 5%) + 0.3 x (-importance-3 events in 48h / 2), clipped",
    }


def free_context(client: BiqClient) -> dict:
    context = {}
    try:
        sample = client.get_free("sample")
        context["sample"] = sample.data_payload
        context["sample_result"] = sample
    except X402Error as exc:  # a stale sample (503) must not kill the report
        context["sample_error"] = str(exc)
    try:
        dashboard = client.get_free("free-dashboard", {"slug": "macro-and-rates"})
        context["macro_result"] = dashboard
        panels = {panel["panelSlug"]: panel for panel in dashboard.data_payload.get("panels", [])}
        context["macro"] = {
            slug: _last_point(panel) for slug, panel in panels.items()
            if slug in ("policy-rate-corridor", "inflation-yoy", "real-and-nominal-10y",
                        "yield-curve-spreads", "unemployment-rate")
        }
    except X402Error as exc:
        context["macro_error"] = str(exc)
    return context


def _last_point(panel):
    series = (panel.get("data") or {}).get("series") or []
    out = []
    for line in series:
        points = line.get("points") or []
        if points:
            last = points[-1]
            out.append({"name": line.get("name"), "t": last.get("t"), "v": last.get("v"),
                        "unit": (panel.get("data") or {}).get("unit")})
    return {"title": panel.get("title"), "series": out, "read": panel.get("analyst_read")}


def render_paid(result, posture, context) -> str:
    payload = result.data_payload or {}
    coins = payload.get("coins") or []
    events = payload.get("events") or []
    flags = payload.get("flags") or []
    as_of = payload.get("asOf") or "?"

    lines = [f"# Blockchain IQ market brief — {as_of}", ""]
    lines.append(
        f"**risk posture: {posture['label'].upper()}** (score {posture['score']:+.2f}; "
        f"weighted 24h move {B.pct(posture['weighted_24h'])}, "
        f"{posture['high_importance_events_48h']} importance-3 event(s) in 48h)"
    )
    lines.append("")
    rows = []
    for coin in coins:
        rows.append([
            str(coin.get("symbol", "")).upper(),
            B.money(coin.get("price")),
            B.pct(coin.get("change24h")),
            B.pct(coin.get("change7d")),
            B.pct(coin.get("change30d")),
            coin.get("marketCapRank") or "—",
        ])
    lines.append(B.table(["coin", "price", "24h", "7d", "30d", "rank"], rows))
    lines.append("")
    lines.append("## next 48 hours")
    if events:
        event_rows = [
            [event.get("date", ""), event.get("time") or "—", event.get("category", ""),
             f"imp {event.get('importance', '?')}", event.get("title", "")]
            for event in sorted(events, key=lambda e: (e.get("date") or "", e.get("time") or ""))
        ]
        lines.append(B.table(["date", "time (ET)", "category", "importance", "event"], event_rows))
    else:
        lines.append("_nothing scheduled in the next 48 hours_")
    lines.append("")
    if flags:
        lines.append("## server flags")
        lines.extend(f"- {flag}" for flag in flags)
        lines.append("")
    lines.append("## how to read it")
    lines.append(
        f"- Posture rule: {posture['rule']}. Treat it as a starting point for a decision, "
        "not a signal to trade."
    )
    weakest = min(coins, key=lambda c: c.get("change24h") if c.get("change24h") is not None else 0) if coins else None
    strongest = max(coins, key=lambda c: c.get("change24h") if c.get("change24h") is not None else 0) if coins else None
    if weakest and strongest:
        lines.append(
            f"- Weakest 24h: {str(weakest.get('symbol')).upper()} {B.pct(weakest.get('change24h'))}; "
            f"strongest: {str(strongest.get('symbol')).upper()} {B.pct(strongest.get('change24h'))}."
        )
    if posture["high_importance_events_48h"]:
        lines.append(
            "- A ranked event inside 48h means headline risk: size positions for a gap, "
            "and prefer limit orders over market orders around the release."
        )
    lines.append("")
    lines.append(B.provenance(result, extra={
        "free context": "Bitcoin network sample + Macro and Rates dashboard (no payment)",
    }))
    return "\n".join(lines)


def render_free(context) -> str:
    lines = ["# Market context without a paid call", ""]
    sample = context.get("sample") or {}
    if sample:
        lines.append("## Bitcoin network activity (free sample)")
        rows = []
        for key, label in (("transactions", "transactions"), ("activeAddresses", "active addresses"),
                           ("fees", "fees")):
            metric = sample.get(key) or {}
            rows.append([label, B.compact(metric.get("value")), metric.get("unit", ""),
                         metric.get("basis", "")[:60]])
        lines.append(B.table(["metric", "value", "unit", "basis"], rows))
        lines.append(f"\nday `{sample.get('asOf')}` from {sample.get('credit', 'AWS Public Blockchain Data')}")
        lines.append("")
    else:
        lines.append(f"_sample unavailable: {context.get('sample_error', 'unknown error')}_")
        lines.append("")
    macro = context.get("macro") or {}
    if macro:
        lines.append("## Macro backdrop (free dashboard: Macro and Rates)")
        for slug, panel in macro.items():
            series = panel.get("series") or []
            latest = series[-1] if series else None
            if latest:
                lines.append(f"- {panel.get('title')}: {latest.get('name')} "
                             f"{B.compact(latest.get('v'))} {latest.get('unit') or ''} "
                             f"(as of {latest.get('t')})")
        lines.append("")
        lines.append("_For the $0.01 brief (prices, moves, 48h events, risk flags) run without "
                     "`--free-only`._")
    else:
        lines.append(f"_macro dashboard unavailable: {context.get('macro_error', 'unknown error')}_")
    lines.append("")
    lines.append("> Free resources only: `/api/x402/v1/sample` and "
                 "`/api/x402/v1/free/dashboards/macro-and-rates`. No payment was asked or made.")
    lines.append(f"> {B.DISCLAIMER}")
    return "\n".join(lines)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Blockchain IQ market brief ($0.01, or free context)")
    parser.add_argument("--free-only", action="store_true", help="use free resources only")
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    parser.add_argument("--max-price-usd", type=float, default=0.01, help="refuse anything pricier")
    parser.add_argument("--out", default="", help="also write the raw JSON here")
    args = parser.parse_args(argv)

    client = BiqClient(load_settings())
    context = free_context(client)
    try:
        if args.free_only:
            B.emit(render_free(context), {"mode": "free", "context": _clean(context)}, args.json)
            return 0
        result = client.get("brief", max_price_usd=args.max_price_usd)
        payload = result.data_payload or {}
        posture = risk_posture(payload.get("coins") or [], payload.get("events") or [])
        if args.out:
            Path(args.out).write_text(json.dumps(result.data, indent=2, ensure_ascii=False), encoding="utf-8")
        document = {
            "mode": "paid",
            "asOf": payload.get("asOf"),
            "risk_posture": posture,
            "coins": payload.get("coins"),
            "events": payload.get("events"),
            "flags": payload.get("flags"),
            "source": result.summary(),
        }
        B.emit(render_paid(result, posture, context), document, args.json)
        return 0
    except X402Error as exc:
        print(f"brief failed: {exc}", file=sys.stderr)
        if getattr(exc, "hint", ""):
            print(f"hint: {exc.hint}", file=sys.stderr)
        return 1


def _clean(context):
    return {key: value for key, value in context.items() if not key.endswith("_result")}


if __name__ == "__main__":
    raise SystemExit(main())

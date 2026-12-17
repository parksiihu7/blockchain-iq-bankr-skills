#!/usr/bin/env python3
"""BIQ stablecoin watch — supply, issuance and control events for USDC and EURC.

Buys ``/stablecoins`` ($0.02) and, with ``--events``, ``/stablecoins/events``
($0.02) for the control events behind the numbers. ``--free-only`` reads the
free peg dashboard and spends nothing.

Why this matters to an agent that holds or prices stablecoins: the peg rarely
moves first. Supply changes, blacklistings and a paused contract move first, and
all three are in this data.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from biq_x402 import BiqClient, X402Error, load_settings  # noqa: E402
from biq_x402 import briefing as B  # noqa: E402

# Thresholds, stated so the grade can be argued with.
WEEKLY_MOVE_WARN = 5.0      # percent of supply in 7 days
BLACKLIST_WARN = 10         # additions in 30 days
UPGRADE_NOTE_DAYS = 30


def _ratio(change, supply) -> float:
    try:
        return float(change) / float(supply) * 100.0
    except (TypeError, ValueError, ZeroDivisionError):
        return 0.0


def assess(entry) -> dict:
    """Turn one token-chain row into a verdict with the reasons that produced it."""
    supply = entry.get("totalSupply")
    changes = entry.get("supplyChange") or {}
    d7_ratio = _ratio(changes.get("d7"), supply)
    flags = []
    severity = "normal"

    if entry.get("paused"):
        flags.append("CRITICAL: the contract is paused")
        severity = "critical"
    if abs(d7_ratio) >= WEEKLY_MOVE_WARN:
        flags.append(f"7d supply moved {B.pct(d7_ratio)} (threshold ±{WEEKLY_MOVE_WARN:g}%)")
        severity = "elevated" if severity == "normal" else severity
    blacklist = entry.get("blacklist") or {}
    if (blacklist.get("adds30d") or 0) >= BLACKLIST_WARN:
        flags.append(f"{blacklist['adds30d']} blacklistings in 30 days")
        severity = "elevated" if severity == "normal" else severity
    if blacklist.get("complete") is False:
        flags.append("blacklist history is incomplete")

    upgraded = B.parse_time(entry.get("lastUpgradeAt"))
    if upgraded:
        age = (dt.datetime.now(dt.timezone.utc) - upgraded).days
        if age <= UPGRADE_NOTE_DAYS:
            flags.append(f"implementation upgraded {age} days ago")
    if entry.get("openGaps"):
        flags.append(f"{entry['openGaps']} day(s) missing from history")

    issuance = entry.get("netIssuance7d") or {}
    net = sum(float(value or 0) for value in issuance.values())
    unlabelled = float(issuance.get("unlabelled") or 0)
    if net and abs(unlabelled) > abs(net) * 0.5:
        flags.append("over half of 7d net issuance came from unlabelled minters")

    return {
        "chain": entry.get("chain"),
        "token": entry.get("token"),
        "severity": severity,
        "flags": flags,
        "d7_ratio": round(d7_ratio, 3),
        "supply": supply,
        "net_issuance_7d": round(net, 2),
        "blacklist_adds_30d": blacklist.get("adds30d"),
        "paused": entry.get("paused"),
    }


def render(result, assessments, events_result=None) -> str:
    entries = result.data_payload or []
    if isinstance(entries, dict):
        entries = entries.get("data") or []
    counts = {}
    for item in assessments:
        counts[item["severity"]] = counts.get(item["severity"], 0) + 1

    lines = ["# Stablecoin watch — Circle USDC and EURC", ""]
    worst = "critical" if counts.get("critical") else "elevated" if counts.get("elevated") else "normal"
    lines.append(f"**worst severity today: {worst.upper()}** "
                 f"({counts.get('critical', 0)} critical, {counts.get('elevated', 0)} elevated, "
                 f"{counts.get('normal', 0)} normal)")
    lines.append("")
    rows = []
    for entry, verdict in zip(entries, assessments):
        changes = entry.get("supplyChange") or {}
        rows.append([
            f"{entry.get('chain')} {entry.get('token')}",
            B.money(entry.get("totalSupply")),
            B.compact(changes.get("d1")),
            B.compact(changes.get("d7")),
            B.compact(changes.get("d30")),
            "yes" if entry.get("paused") else "no",
            (entry.get("blacklist") or {}).get("adds30d", "—"),
            verdict["severity"],
        ])
    lines.append(B.table(["token", "supply", "1d Δ", "7d Δ", "30d Δ", "paused", "blacklist 30d", "grade"],
                        rows))
    lines.append("")
    lines.append("## per token")
    for entry, verdict in zip(entries, assessments):
        issuance = entry.get("netIssuance7d") or {}
        lines.append(f"### {entry.get('chain')} {entry.get('token')} — {verdict['severity']}")
        lines.append(B.kv([
            ("as of", f"{entry.get('asOfDay')} (block {entry.get('asOfBlock')})"),
            ("supply", B.money(entry.get("totalSupply"))),
            ("7d net issuance", f"{B.compact(verdict['net_issuance_7d'])} "
                                f"(CCTP v1 {B.compact(issuance.get('cctpV1'))}, "
                                f"v2 {B.compact(issuance.get('cctpV2'))}, "
                                f"gateway {B.compact(issuance.get('gateway'))}, "
                                f"unlabelled {B.compact(issuance.get('unlabelled'))})"),
            ("mints / burns 7d", f"{entry.get('mints7d')} / {entry.get('burns7d')}"),
            ("blacklist", f"{entry.get('blacklist', {}).get('current')} addresses "
                          f"(+{entry.get('blacklist', {}).get('adds30d')} / "
                          f"-{entry.get('blacklist', {}).get('removes30d')} in 30d)"),
            ("last control event", f"{(entry.get('lastControlEvent') or {}).get('type')} "
                                   f"{(entry.get('lastControlEvent') or {}).get('time')}"),
        ]))
        if verdict["flags"]:
            for flag in verdict["flags"]:
                lines.append(f"- {flag}")
        lines.append("")

    if events_result is not None:
        payload = events_result.data_payload or {}
        events = payload.get("events") or []
        lines.append(f"## control events since {payload.get('since')} ({len(events)} shown)")
        if events:
            rows = [[event.get("time", "")[:19], event.get("chain"), event.get("token"),
                     event.get("type"), event.get("event"), str(event.get("subject") or "")[:14]]
                    for event in events[:25]]
            lines.append(B.table(["time (UTC)", "chain", "token", "type", "event", "subject"], rows))
        else:
            lines.append("_none in range_")
        lines.append("")

    lines.append("## rules behind the grade")
    lines.append(f"- paused contract -> critical; ±{WEEKLY_MOVE_WARN:g}% weekly supply move or "
                 f"≥{BLACKLIST_WARN} blacklistings in 30 days -> elevated.")
    lines.append("- An implementation upgrade in the last "
                 f"{UPGRADE_NOTE_DAYS} days, missing history days, or mostly unlabelled issuance is noted "
                 "but does not raise the grade.")
    lines.append("")
    lines.append(B.provenance(result, extra=(
        {"events": f"`/api/x402/v1/stablecoins/events` ({events_result.price_text}, "
                   f"tx `{events_result.transaction or 'unreported'}`)"} if events_result else None)))
    return "\n".join(lines)


def render_free(dashboard_result, peg_dashboard_result=None) -> str:
    payload = dashboard_result.data_payload or {}
    panels = {panel["panelSlug"]: panel for panel in payload.get("panels", [])}
    lines = ["# Stablecoin peg dashboard (free)", ""]
    now_panel = panels.get("peg-status-now")
    if now_panel:
        bars = (now_panel.get("data") or {}).get("bars") or (now_panel.get("data") or {}).get("series") or []
        lines.append("## peg status today")
        for item in bars[:10]:
            if "label" in item:
                lines.append(f"- {item.get('label')}: {item.get('value')}")
            else:
                points = item.get("points") or []
                if points:
                    lines.append(f"- {item.get('name')}: {points[-1].get('v')} (as of {points[-1].get('t')})")
    history = panels.get("peg-status-history")
    if history:
        lines.append("")
        lines.append("## peg status by day")
        for line in (history.get("data") or {}).get("series") or []:
            points = (line.get("points") or [])[-7:]
            if points:
                rendered = ", ".join(f"{str(p.get('t'))[:10]} {p.get('v')}" for p in points)
                lines.append(f"- {line.get('name')}: {rendered}")
    rlusd = panels.get("rlusd-supply-by-chain")
    if rlusd:
        lines.append("")
        lines.append("## RLUSD supply by chain")
        for line in (rlusd.get("data") or {}).get("series") or []:
            points = line.get("points") or []
            if points:
                lines.append(f"- {line.get('name')}: {B.money(points[-1].get('v'))} "
                             f"(as of {str(points[-1].get('t'))[:10]})")
    lines.append("")
    lines.append("> Free resource only: `/api/x402/v1/free/dashboards/stablecoin-peg-and-rlusd`. "
                 "No payment was made. For Circle supply, issuance and control events "
                 "($0.02) run without `--free-only`.")
    lines.append(f"> {B.DISCLAIMER}")
    return "\n".join(lines)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Blockchain IQ stablecoin watch ($0.02 per call)")
    parser.add_argument("--events", action="store_true", help="also buy the control-event feed (+$0.02)")
    parser.add_argument("--since", default="", help="events since YYYY-MM-DD (default server: 30 days)")
    parser.add_argument("--chain", default="", help="events chain filter: ethereum, base, arbitrum")
    parser.add_argument("--free-only", action="store_true")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--max-spend-usd", type=float, default=None)
    parser.add_argument("--out", default="")
    args = parser.parse_args(argv)

    overrides = {"max_spend_usd": args.max_spend_usd} if args.max_spend_usd is not None else None
    client = BiqClient(load_settings(overrides=overrides))

    if args.free_only:
        try:
            dashboard = client.get_free("free-dashboard", {"slug": "stablecoin-peg-and-rlusd"})
        except X402Error as exc:
            print(f"free dashboard failed: {exc}", file=sys.stderr)
            return 1
        B.emit(render_free(dashboard), {"mode": "free", "dashboard": dashboard.data}, args.json)
        return 0

    try:
        result = client.get("stablecoins", max_price_usd=0.02)
    except X402Error as exc:
        print(f"stablecoin snapshot failed: {exc}", file=sys.stderr)
        return 1
    entries = result.data_payload or []
    if isinstance(entries, dict):
        entries = entries.get("data") or []
    assessments = [assess(entry) for entry in entries]

    events_result = None
    events_error = ""
    if args.events:
        params = {}
        if args.since:
            params["since"] = args.since
        if args.chain:
            params["chain"] = args.chain
        try:
            events_result = client.get("stablecoin-events", params, max_price_usd=0.02)
        except X402Error as exc:
            events_error = str(exc)

    if args.out:
        document = {"snapshot": result.data,
                    "events": events_result.data if events_result else None,
                    "assessments": assessments}
        Path(args.out).write_text(json.dumps(document, indent=2, ensure_ascii=False), encoding="utf-8")

    text = render(result, assessments, events_result)
    if events_error:
        text = text.replace("\n## rules behind the grade",
                            f"\n_events feed failed: {events_error}_\n\n## rules behind the grade")
    B.emit(text, {"mode": "paid", "assessments": assessments, "source": result.summary(),
                  "events": events_result.summary() if events_result else None}, args.json)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

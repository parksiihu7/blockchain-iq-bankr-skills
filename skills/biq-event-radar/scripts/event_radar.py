#!/usr/bin/env python3
"""BIQ event radar — what is on the tape, and when an agent should stand down.

Buys one call to ``/event-risk`` ($0.05 by default; ``--days`` and
``--min-importance`` narrow it) and pairs it with the free Macro and Rates
dashboard, so the events arrive with the backdrop they move against.

The output is deliberately operational: a ranked calendar, the windows where a
headline is most likely, and a plain instruction per window that an agent can
follow without judgement ("no new market orders from T-30min to T+30min").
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

CATEGORY_WHY = {
    "Monetary": "rate decisions reprice the whole curve; crypto beta follows within minutes",
    "Macro": "a data surprise moves front-end yields, and the dollar with them",
    "Treasury": "auctions drain liquidity for a day; funding stress shows up first in the long end",
    "Regulatory": "rules land on specific tokens and venues, not on the market evenly",
    "Crypto": "chain- or token-specific: matters most to whoever holds that asset",
}
IMPORTANCE_LABEL = {3: "high", 2: "medium", 1: "low"}
BLACKOUT_MINUTES = 30


def free_backdrop(client: BiqClient) -> dict:
    backdrop = {}
    try:
        dashboard = client.get_free("free-dashboard", {"slug": "macro-and-rates"})
        panels = {panel["panelSlug"]: panel for panel in dashboard.data_payload.get("panels", [])}
        wanted = ("policy-rate-corridor", "inflation-yoy", "unemployment-rate", "real-and-nominal-10y")
        for slug in wanted:
            panel = panels.get(slug)
            if not panel:
                continue
            series = (panel.get("data") or {}).get("series") or []
            points = []
            for line in series:
                if line.get("points"):
                    last = line["points"][-1]
                    points.append({"name": line.get("name"), "t": last.get("t"), "v": last.get("v")})
            backdrop[slug] = {
                "title": panel.get("title"),
                "unit": (panel.get("data") or {}).get("unit"),
                "points": points,
                "read": panel.get("analyst_read"),
            }
    except X402Error as exc:
        backdrop["_error"] = str(exc)
    return backdrop


def event_window(event) -> str:
    """``2026-12-18 08:30 ET`` or just the date, using the server's own strings."""
    date = event.get("date") or "?"
    time = event.get("time")
    return f"{date} {time} ET" if time else f"{date} (all day)"


def build_blackouts(events) -> list:
    windows = []
    for event in events:
        if int(event.get("importance") or 0) < 2:
            continue
        date = event.get("date")
        time_text = event.get("time")
        if not date or not time_text:
            windows.append({
                "event": event,
                "label": f"{date or '?'} (all day)",
                "advice": "dated but untimed: avoid new leverage across the whole day",
            })
            continue
        try:
            started = dt.datetime.strptime(f"{date} {time_text}", "%Y-%m-%d %H:%M")
        except ValueError:
            windows.append({"event": event, "label": f"{date} {time_text}",
                            "advice": "time format not recognised; treat as all-day risk"})
            continue
        before = (started - dt.timedelta(minutes=BLACKOUT_MINUTES)).strftime("%H:%M")
        after = (started + dt.timedelta(minutes=BLACKOUT_MINUTES)).strftime("%H:%M")
        importance = int(event.get("importance") or 0)
        advice = (
            f"no new market orders {before}-{after} ET; cancel stale resting orders"
            if importance >= 3
            else f"prefer limit orders {before}-{after} ET"
        )
        windows.append({"event": event, "label": event_window(event), "advice": advice})
    return windows


def render(result, backdrop) -> str:
    payload = result.data_payload or {}
    events = payload.get("events") or []
    days = payload.get("days")
    start = payload.get("from")
    high = payload.get("highImportance")
    counts = {}
    for event in events:
        key = str(event.get("category") or "?")
        counts[key] = counts.get(key, 0) + 1

    lines = [f"# Event radar — {start} + {days} days", ""]
    summary = [("events", len(events)), ("importance 3", high if high is not None else
                                         sum(1 for e in events if int(e.get("importance") or 0) >= 3))]
    if counts:
        summary.append(("by category", ", ".join(f"{k} {v}" for k, v in sorted(counts.items()))))
    lines.append(B.kv(summary))
    lines.append("")

    if backdrop and "_error" not in backdrop:
        lines.append("## backdrop (free Macro and Rates dashboard)")
        for panel in backdrop.values():
            for point in panel.get("points", [])[:1]:
                lines.append(f"- {panel.get('title')}: {point.get('name')} "
                             f"{B.compact(point.get('v'))} {panel.get('unit') or ''} "
                             f"(as of {str(point.get('t'))[:10]})")
        lines.append("")

    lines.append("## calendar")
    if events:
        ordered = sorted(events, key=lambda e: (-int(e.get("importance") or 0), e.get("date") or "",
                                                e.get("time") or ""))
        rows = []
        for event in ordered:
            rows.append([
                event.get("date") or "?",
                event.get("time") or "—",
                IMPORTANCE_LABEL.get(int(event.get("importance") or 0), str(event.get("importance"))),
                event.get("category") or "",
                event.get("region") or "",
                str(event.get("title") or "")[:58],
            ])
        lines.append(B.table(["date", "time (ET)", "importance", "category", "region", "event"], rows))
    else:
        lines.append("_nothing matches this filter_")
    lines.append("")

    lines.append("## why these matter")
    for category in sorted(counts):
        lines.append(f"- **{category}** ({counts[category]}): {CATEGORY_WHY.get(category, 'see the event detail')}")
    lines.append("")

    windows = build_blackouts(events)
    lines.append(f"## exposure windows (importance 2-3, ±{BLACKOUT_MINUTES} min)")
    if windows:
        for window in windows:
            lines.append(f"- {window['label']} — {window['event'].get('title')}: {window['advice']}")
    else:
        lines.append("_no importance 2-3 events in range: an agent may trade normally_")
    lines.append("")
    lines.append("## agent instruction")
    if high:
        lines.append(f"- Treat the {high} high-importance event(s) as scheduled volatility: reduce "
                     "position size into the window rather than after it.")
    else:
        lines.append("- No high-importance events in range; keep the standing plan and normal order type.")
    lines.append("- Event times are US Eastern (ET). Convert before automating: "
                 f"{B.utc_now()} is the reference clock.")
    lines.append("")
    lines.append(B.provenance(result))
    return "\n".join(lines)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Blockchain IQ event radar ($0.05)")
    parser.add_argument("--days", type=int, default=7, help="1-90, default 7")
    parser.add_argument("--min-importance", type=int, default=1, choices=(1, 2, 3))
    parser.add_argument("--free-only", action="store_true",
                        help="only the free macro dashboard: no calendar, no spend")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--max-price-usd", type=float, default=0.05)
    parser.add_argument("--out", default="")
    args = parser.parse_args(argv)

    if not 1 <= args.days <= 90:
        print("--days must be between 1 and 90", file=sys.stderr)
        return 2

    client = BiqClient(load_settings())
    backdrop = free_backdrop(client)

    if args.free_only:
        lines = ["# Macro backdrop (free dashboard only — no calendar bought)", ""]
        if "_error" in backdrop:
            lines.append(f"_unavailable: {backdrop['_error']}_")
        else:
            for panel in backdrop.values():
                for point in panel.get("points", [])[:1]:
                    lines.append(f"- {panel.get('title')}: {point.get('name')} "
                                 f"{B.compact(point.get('v'))} {panel.get('unit') or ''} "
                                 f"(as of {str(point.get('t'))[:10]})")
            lines.append("")
            lines.append("_For the dated calendar ($0.05) run without `--free-only`._")
        lines.append("")
        lines.append("> Free resource only: `/api/x402/v1/free/dashboards/macro-and-rates`. "
                     "No payment was made.")
        lines.append(f"> {B.DISCLAIMER}")
        B.emit("\n".join(lines), {"mode": "free", "backdrop": backdrop}, args.json)
        return 0

    try:
        result = client.get("event-risk", {"days": args.days, "minImportance": args.min_importance},
                            max_price_usd=args.max_price_usd)
    except X402Error as exc:
        print(f"event radar failed: {exc}", file=sys.stderr)
        return 1
    payload = result.data_payload or {}
    if args.out:
        Path(args.out).write_text(json.dumps(result.data, indent=2, ensure_ascii=False), encoding="utf-8")
    document = {
        "mode": "paid",
        "from": payload.get("from"),
        "days": payload.get("days"),
        "highImportance": payload.get("highImportance"),
        "events": payload.get("events"),
        "windows": [{"label": w["label"], "title": w["event"].get("title"), "advice": w["advice"]}
                    for w in build_blackouts(payload.get("events") or [])],
        "source": result.summary(),
    }
    B.emit(render(result, backdrop), document, args.json)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Formatting helpers shared by the skills.

Reports are plain Markdown with a provenance footer, because they are read by
two kinds of reader: an agent that wants stable key/value lines, and a person
who wants a table that lines up.
"""

from __future__ import annotations

import datetime as _dt
import json
import sys
from decimal import Decimal
from typing import Any, Dict, Iterable, Optional, Sequence

DISCLAIMER = "Market data and analysis, not investment advice."


# ---------------------------------------------------------------- primitives
def money(value: Any, decimals: int = 2) -> str:
    if value is None:
        return "—"
    try:
        number = Decimal(str(value))
    except Exception:
        return str(value)
    if abs(number) >= 1_000_000_000:
        return f"${number / Decimal(1_000_000_000):,.2f}B"
    if abs(number) >= 1_000_000:
        return f"${number / Decimal(1_000_000):,.2f}M"
    if abs(number) >= 1_000:
        return f"${number:,.0f}"
    return f"${number:,.{decimals}f}"


def compact(value: Any) -> str:
    if value is None:
        return "—"
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value)
    if abs(number) >= 1_000_000_000:
        return f"{number / 1_000_000_000:,.2f}B"
    if abs(number) >= 1_000_000:
        return f"{number / 1_000_000:,.2f}M"
    if number == 0:
        return "0"
    if abs(number) >= 1_000:
        return f"{number:,.0f}" if float(number).is_integer() else f"{number:,.1f}"
    if abs(number) >= 1:
        return f"{number:,.2f}"
    return f"{number:.4f}"


def pct(value: Any, places: int = 2) -> str:
    if value is None:
        return "—"
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value)
    return f"{number:+.{places}f}%"


def signed(value: Any, places: int = 2) -> str:
    if value is None:
        return "—"
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value)
    return f"{number:+.{places}f}"


def parse_time(value: Any) -> Optional[_dt.datetime]:
    if not value:
        return None
    text = str(value).replace("Z", "+00:00")
    try:
        parsed = _dt.datetime.fromisoformat(text)
    except ValueError:
        for fmt in ("%Y-%m-%d", "%Y-%m-%d %H:%M"):
            try:
                parsed = _dt.datetime.strptime(str(value), fmt)
                break
            except ValueError:
                continue
        else:
            return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=_dt.timezone.utc)
    return parsed


def age_text(value: Any) -> str:
    parsed = parse_time(value)
    if parsed is None:
        return "unknown"
    now = _dt.datetime.now(_dt.timezone.utc)
    delta = now - parsed
    seconds = int(delta.total_seconds())
    if seconds < 0:
        return f"in {-seconds // 60} min"
    if seconds < 3600:
        return f"{seconds // 60} min old"
    if seconds < 86400 * 2:
        return f"{seconds // 3600} h old"
    return f"{seconds // 86400} d old"


def utc_now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


# -------------------------------------------------------------------- tables
def table(headers: Sequence[str], rows: Iterable[Sequence[Any]], align: Optional[str] = None) -> str:
    rows = [[("" if cell is None else str(cell)) for cell in row] for row in rows]
    widths = [len(str(header)) for header in headers]
    for row in rows:
        for index, cell in enumerate(row):
            if index < len(widths):
                widths[index] = max(widths[index], len(cell))
    lines = ["| " + " | ".join(str(h).ljust(widths[i]) for i, h in enumerate(headers)) + " |"]
    lines.append("|" + "|".join("-" * (width + 2) for width in widths) + "|")
    for row in rows:
        lines.append("| " + " | ".join(cell.ljust(widths[i]) for i, cell in enumerate(row)) + " |")
    return "\n".join(lines)


def kv(pairs: Sequence[Sequence[Any]], indent: str = "") -> str:
    width = max((len(str(pair[0])) for pair in pairs), default=0)
    return "\n".join(f"{indent}{str(key).ljust(width)} : {value}" for key, value in pairs)


# ------------------------------------------------------------------ provenance
def provenance(result, *, extra: Optional[Dict[str, Any]] = None) -> str:
    """One footer that says what was called, what it cost and where it came from."""
    lines = []
    price = "free" if not getattr(result, "paid", False) else result.price_text
    line = f"source: Blockchain IQ x402 — `{result.path}` ({price})"
    if getattr(result, "paid", False):
        line += f", tx `{result.transaction or 'unreported'}`"
    lines.append(line)
    if extra:
        for key, value in extra.items():
            lines.append(f"{key}: {value}")
    lines.append(DISCLAIMER)
    return "\n".join(f"> {item}" for item in lines)


def emit(text: str, as_json: Any = None, json_mode: bool = False) -> None:
    if json_mode:
        json.dump(as_json if as_json is not None else {"text": text}, sys.stdout,
                  indent=2, ensure_ascii=False)
        sys.stdout.write("\n")
    else:
        sys.stdout.write(text.rstrip() + "\n")


def clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


def score_band(score: float) -> str:
    if score >= 0.75:
        return "high"
    if score >= 0.45:
        return "elevated"
    if score >= 0.2:
        return "normal"
    return "quiet"

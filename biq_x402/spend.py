"""Spend guard and a plain-text ledger of every paid call.

An agent that can pay per call needs a ceiling it cannot talk itself past, and
a receipt trail a human can read. Both live here:

* ``SpendGuard.check`` refuses a call that would breach the per-run cap
  (``BIQ_MAX_SPEND_USD``) or the per-call ceiling (``BIQ_MAX_PRICE_USD``).
* ``SpendGuard.record`` appends one JSON line per attempt to
  ``BIQ_LEDGER_PATH`` (default ``.biq-spend.jsonl``) with the price, the
  settlement transaction hash and the payer address. No key material, no
  signatures.
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import asdict, dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, List, Optional

from .errors import BudgetExceeded, PriceTooHigh


@dataclass
class LedgerEntry:
    ts: str
    path: str
    price_usd: str
    status: str  # settled | rejected | dry-run
    network: str = ""
    payer: str = ""
    pay_to: str = ""
    transaction: str = ""
    reason: str = ""

    def to_json(self) -> str:
        return json.dumps(asdict(self), separators=(",", ":"), ensure_ascii=False)


class SpendGuard:
    def __init__(self, *, cap_usd: float = 0.05, max_price_usd: Optional[float] = 0.05,
                 ledger_path: Path | str = ".biq-spend.jsonl", dry_run: bool = False):
        self.cap_usd = Decimal(str(cap_usd))
        self.max_price_usd = None if max_price_usd is None else Decimal(str(max_price_usd))
        self.ledger_path = Path(ledger_path)
        self.dry_run = dry_run
        self.session_spent = Decimal("0")
        self.session_calls = 0

    @property
    def remaining_usd(self) -> Decimal:
        left = self.cap_usd - self.session_spent
        return left if left > 0 else Decimal("0")

    def check(self, price_usd: Optional[Decimal], path: str = "") -> None:
        if self.dry_run or price_usd is None:
            return
        if self.max_price_usd is not None and price_usd > self.max_price_usd:
            raise PriceTooHigh(
                price_usd=_fmt(price_usd), limit_usd=_fmt(self.max_price_usd), path=path
            )
        if price_usd > self.remaining_usd:
            raise BudgetExceeded(
                price_usd=_fmt(price_usd), remaining_usd=_fmt(self.remaining_usd), cap_usd=_fmt(self.cap_usd)
            )

    def reserve(self, price_usd: Optional[Decimal]) -> None:
        """Count a price against the budget before the request is sent."""
        if self.dry_run or price_usd is None:
            return
        self.session_spent += price_usd
        self.session_calls += 1

    def record(self, entry: LedgerEntry) -> None:
        try:
            self.ledger_path.parent.mkdir(parents=True, exist_ok=True)
            existed = self.ledger_path.exists()
            with self.ledger_path.open("a", encoding="utf-8") as handle:
                handle.write(entry.to_json() + "\n")
            if not existed:
                try:
                    os.chmod(self.ledger_path, 0o600)
                except OSError:
                    pass
        except OSError:
            # A ledger that cannot be written must not lose the payment result.
            pass

    def entries(self, limit: Optional[int] = None) -> List[LedgerEntry]:
        if not self.ledger_path.exists():
            return []
        rows: List[LedgerEntry] = []
        try:
            with self.ledger_path.open("r", encoding="utf-8") as handle:
                for line in handle:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        document = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    known = {key: document.get(key, "") for key in LedgerEntry.__dataclass_fields__}
                    rows.append(LedgerEntry(**known))
        except OSError:
            return rows
        if limit is not None:
            return rows[-limit:]
        return rows

    def summary(self) -> Dict[str, Any]:
        rows = self.entries()
        settled = [row for row in rows if row.status == "settled"]
        total = _sum(settled)
        today = time.strftime("%Y-%m-%d", time.gmtime())
        today_rows = [row for row in settled if row.ts.startswith(today)]
        return {
            "ledger": str(self.ledger_path),
            "calls_settled": len(settled),
            "spent_total_usd": _fmt(total),
            "spent_today_usd": _fmt(_sum(today_rows)),
            "session_spent_usd": _fmt(self.session_spent),
            "session_cap_usd": _fmt(self.cap_usd),
            "last": asdict(rows[-1]) if rows else None,
        }


def _sum(rows: List[LedgerEntry]) -> Decimal:
    total = Decimal("0")
    for row in rows:
        try:
            total += Decimal(row.price_usd or "0")
        except Exception:
            continue
    return total


def _fmt(value: Decimal) -> str:
    text = format(Decimal(value).normalize(), "f")
    return text if "." in text else text + ".00"

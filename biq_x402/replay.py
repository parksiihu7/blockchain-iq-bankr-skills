"""Replay a recorded x402 session from a JSON file — zero network, zero spend.

Set ``BIQ_REPLAY=tests/fixtures/brief.json`` and every request is answered from
that file. It exists so the skills' paid paths can be tested (and shown to a
judge) without a funded wallet, and so a live session can be re-examined later.

File format::

    {
      "base_url": "https://www.blockchainiq.co",
      "responses": [
        {
          "url": "https://www.blockchainiq.co/api/x402/v1/brief",
          "status": 402,
          "headers": {"payment-required": "<base64>"},
          "body": {"error": "Payment required"},
          "repeatable": true
        },
        {
          "url": "https://www.blockchainiq.co/api/x402/v1/brief",
          "requires_headers": ["PAYMENT-SIGNATURE"],
          "status": 200,
          "headers": {"payment-response": "<base64>"},
          "body": {"data": {...}}
        }
      ]
    }
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional

from .errors import ConfigError, TransportError
from .transport import Headers, Response


class ReplayTransport:
    """A stand-in for :class:`biq_x402.transport.Transport` backed by a JSON file."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        try:
            document = json.loads(self.path.read_text(encoding="utf-8"))
        except OSError as exc:
            raise ConfigError(f"BIQ_REPLAY file could not be read: {exc}")
        except json.JSONDecodeError as exc:
            raise ConfigError(f"BIQ_REPLAY file is not JSON: {exc}")
        entries = document.get("responses")
        if not isinstance(entries, list):
            raise ConfigError("BIQ_REPLAY file needs a 'responses' list")
        self.entries: List[Dict[str, Any]] = []
        for entry in entries:
            record = dict(entry)
            record["_used"] = 0
            self.entries.append(record)
        self.requests: List[Dict[str, Any]] = []

    def get(self, url: str, headers: Optional[Mapping[str, str]] = None,
            timeout: Optional[float] = None) -> Response:
        lowered = {key.lower() for key in (headers or {})}
        self.requests.append({"url": url, "headers": sorted(lowered)})
        candidates = [entry for entry in self.entries if self._url_matches(entry, url)]
        if not candidates:
            raise TransportError(f"no recorded response for {url} in {self.path.name}")
        for entry in candidates:
            if not self._allowed(entry):
                continue
            if not self._headers_ok(entry, lowered):
                continue
            entry["_used"] += 1
            return self._build(entry, url)
        raise TransportError(f"every recorded response for {url} is already used up")

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def _url_matches(entry: Dict[str, Any], url: str) -> bool:
        recorded = str(entry.get("url", ""))
        if recorded == url:
            return True
        if entry.get("match") == "path":
            from urllib.parse import urlsplit

            return urlsplit(recorded).path == urlsplit(url).path
        return False

    @staticmethod
    def _allowed(entry: Dict[str, Any]) -> bool:
        if entry.get("repeatable"):
            return True
        return entry.get("_used", 0) < int(entry.get("max_uses", 1))

    @staticmethod
    def _headers_ok(entry: Dict[str, Any], lowered: set) -> bool:
        for required in entry.get("requires_headers") or []:
            if required.lower() not in lowered:
                return False
        for forbidden in entry.get("without_headers") or []:
            if forbidden.lower() in lowered:
                return False
        return True

    @staticmethod
    def _build(entry: Dict[str, Any], url: str) -> Response:
        body = entry.get("body", "")
        if isinstance(body, (dict, list)):
            raw = json.dumps(body).encode("utf-8")
        elif isinstance(body, str):
            raw = body.encode("utf-8")
        else:
            raw = b""
        return Response(
            status=int(entry.get("status", 200)),
            headers=Headers(entry.get("headers") or {}),
            body=raw,
            url=url,
            elapsed=0.0,
        )

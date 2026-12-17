"""HTTP transport: one GET, timeouts, bounded retries, and honest error mapping.

Only the standard library is used (``urllib``), so the client needs no install
step. Retrying is safe for these resources because every request is an
idempotent GET and a replayed x402 payment carries the same single-use nonce:
the server either settles it once or rejects it, it cannot charge twice.
"""

from __future__ import annotations

import json
import random
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Dict, Mapping, Optional

from .errors import TransportError


class Headers:
    """Case-insensitive, read-only view over HTTP headers."""

    def __init__(self, items: Optional[Mapping[str, str]] = None):
        self._items: Dict[str, str] = {}
        if items:
            for key, value in items.items():
                self._items[key.lower()] = value

    def get(self, name: str, default: Optional[str] = None) -> Optional[str]:
        return self._items.get(name.lower(), default)

    def __contains__(self, name: str) -> bool:
        return name.lower() in self._items

    def keys(self):
        return list(self._items.keys())

    def as_dict(self) -> Dict[str, str]:
        return dict(self._items)

    def __repr__(self) -> str:  # pragma: no cover - debugging helper
        return f"Headers({self._items!r})"


@dataclass
class Response:
    status: int
    headers: Headers
    body: bytes
    url: str
    elapsed: float = 0.0

    @property
    def text(self) -> str:
        try:
            return self.body.decode("utf-8", errors="replace")
        except Exception:  # pragma: no cover - defensive
            return ""

    def json(self):
        """Parsed JSON body, or ``None`` when the body is not JSON."""
        try:
            return json.loads(self.text) if self.text else None
        except json.JSONDecodeError:
            return None

    def body_snippet(self, limit: int = 300) -> str:
        text = " ".join(self.text.split())
        return text[:limit]


class Transport:
    """A thin, retrying GET client."""

    RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})

    def __init__(self, *, timeout: float = 20.0, retries: int = 2, user_agent: str = "",
                 sleep=time.sleep, backoff: float = 0.4, jitter: float = 0.2):
        self.timeout = timeout
        self.retries = max(0, int(retries))
        self.user_agent = user_agent
        self._sleep = sleep
        self.backoff = backoff
        self.jitter = jitter

    def get(self, url: str, headers: Optional[Mapping[str, str]] = None,
            timeout: Optional[float] = None) -> Response:
        scheme = urllib.parse.urlsplit(url).scheme
        if scheme not in ("http", "https"):
            raise TransportError(f"refusing to call a non-HTTP url: {url}")

        last_error: Optional[Exception] = None
        attempts = self.retries + 1
        for attempt in range(attempts):
            started = time.monotonic()
            try:
                response = self._once(url, headers, timeout)
            except TransportError as exc:
                last_error = exc
                if attempt + 1 >= attempts:
                    exc.attempts = attempts
                    raise
                self._wait(attempt, None)
                continue
            response.elapsed = time.monotonic() - started
            if response.status in self.RETRY_STATUSES and attempt + 1 < attempts:
                # 503 is a normal answer for this API ("stale data, not charged"),
                # so it is surfaced to the caller after the retries run out.
                self._wait(attempt, response.headers.get("retry-after"))
                continue
            return response
        if last_error:
            raise last_error
        raise TransportError(f"no response from {url}")  # pragma: no cover

    def _wait(self, attempt: int, retry_after: Optional[str]) -> None:
        delay = self.backoff * (2 ** attempt)
        if retry_after:
            try:
                delay = max(delay, min(float(retry_after), 5.0))
            except ValueError:
                pass
        if self.jitter:
            delay += random.uniform(0, self.jitter)
        self._sleep(delay)

    def _once(self, url: str, headers: Optional[Mapping[str, str]],
              timeout: Optional[float]) -> Response:
        request_headers = {"Accept": "application/json"}
        if self.user_agent:
            request_headers["User-Agent"] = self.user_agent
        if headers:
            request_headers.update({k: v for k, v in headers.items()})
        request = urllib.request.Request(url, headers=request_headers, method="GET")
        try:
            with urllib.request.urlopen(request, timeout=timeout or self.timeout) as handle:
                body = handle.read()
                return Response(
                    status=getattr(handle, "status", 200),
                    headers=Headers(dict(handle.headers.items())),
                    body=body,
                    url=handle.geturl(),
                )
        except urllib.error.HTTPError as exc:
            body = b""
            try:
                body = exc.read()
            except Exception:  # pragma: no cover - body may be gone
                pass
            return Response(
                status=exc.code,
                headers=Headers(dict(exc.headers.items()) if exc.headers else {}),
                body=body,
                url=url,
            )
        except (socket.timeout, TimeoutError) as exc:
            raise TransportError(
                f"the request to {_short(url)} timed out after {timeout or self.timeout:g}s",
                hint="retry, or raise BIQ_TIMEOUT_SECONDS",
            ) from exc
        except urllib.error.URLError as exc:
            reason = getattr(exc, "reason", exc)
            raise TransportError(
                f"could not reach {_short(url)}: {reason}",
                hint="check the network, DNS and BIQ_BASE_URL",
            ) from exc
        except (ConnectionError, OSError) as exc:
            raise TransportError(f"connection failed for {_short(url)}: {exc}") from exc


def _short(url: str, limit: int = 120) -> str:
    return url if len(url) <= limit else url[: limit - 3] + "..."

"""Friendly names for the Blockchain IQ x402 resources this package uses.

The catalog is the authority (``GET /api/x402/v1``); these aliases save typing
and let the skills distinguish free resources from priced ones, which is what
keeps a run cheap.
"""

from __future__ import annotations

from typing import Dict, Iterable, List, Optional

from .config import API_PREFIX

#: Aliases -> catalog path. Prices are those of the catalog on 2026-12-17.
RESOURCES: Dict[str, Dict[str, object]] = {
    "catalog": {"path": f"{API_PREFIX}", "price": "free", "title": "Catalog"},
    "sample": {"path": f"{API_PREFIX}/sample", "price": "free", "title": "Free Bitcoin network sample"},
    "free-dashboards": {"path": f"{API_PREFIX}/free/dashboards", "price": "free",
                        "title": "Free dashboards"},
    "free-dashboard": {"path": f"{API_PREFIX}/free/dashboards/{{slug}}", "price": "free",
                       "title": "One free dashboard"},
    "brief": {"path": f"{API_PREFIX}/brief", "price": "$0.01", "title": "Market brief"},
    "brief-pro": {"path": f"{API_PREFIX}/brief-pro", "price": "$0.50", "title": "Brief Pro"},
    "event-risk": {"path": f"{API_PREFIX}/event-risk", "price": "$0.05", "title": "Event risk"},
    "calendar": {"path": f"{API_PREFIX}/calendar", "price": "$0.03", "title": "Economic calendar"},
    "macro": {"path": f"{API_PREFIX}/macro", "price": "$0.05", "title": "US macro indicators"},
    "network": {"path": f"{API_PREFIX}/network/{{chain}}", "price": "$0.03", "title": "One network"},
    "networks": {"path": f"{API_PREFIX}/networks", "price": "$0.10", "title": "All networks"},
    "stablecoins": {"path": f"{API_PREFIX}/stablecoins", "price": "$0.02", "title": "USDC/EURC snapshot"},
    "stablecoin-events": {"path": f"{API_PREFIX}/stablecoins/events", "price": "$0.02",
                          "title": "USDC/EURC control events"},
    "stablecoin-history": {"path": f"{API_PREFIX}/stablecoins/history", "price": "$0.02",
                           "title": "USDC/EURC daily history"},
    "oracle-price": {"path": f"{API_PREFIX}/oracle/price/{{symbol}}", "price": "$0.03",
                     "title": "Signed oracle price"},
    "oracle-keys": {"path": f"{API_PREFIX}/oracle/keys", "price": "free", "title": "Oracle public keys"},
    "oracle-log": {"path": f"{API_PREFIX}/oracle/log/{{day}}", "price": "free", "title": "Oracle daily log"},
    "x402-market": {"path": f"{API_PREFIX}/x402-market", "price": "$0.02", "title": "x402 conformance index"},
    "x402-seller-history": {"path": f"{API_PREFIX}/x402-seller-history", "price": "$0.05",
                            "title": "One seller's history"},
    "market-cap": {"path": f"{API_PREFIX}/market-cap", "price": "$0.02", "title": "BIQ Market Cap"},
    "indices": {"path": f"{API_PREFIX}/indices", "price": "$0.03", "title": "Indices"},
    "reports": {"path": f"{API_PREFIX}/reports", "price": "free", "title": "Reports index"},
    "research": {"path": f"{API_PREFIX}/research", "price": "free", "title": "Coin research index"},
    "dispatch": {"path": f"{API_PREFIX}/dispatch", "price": "free", "title": "Dispatches index"},
    "agent-trust-demo": {"path": f"{API_PREFIX}/agent-trust/demo", "price": "free",
                         "title": "Agent Trust demo"},
    "glossary": {"path": f"{API_PREFIX}/glossary", "price": "$0.05", "title": "Crypto glossary"},
}

#: Paths that never ask for payment (exact, or a documented template).
FREE_PATHS = (
    f"{API_PREFIX}",
    f"{API_PREFIX}/sample",
    f"{API_PREFIX}/free/dashboards",
    f"{API_PREFIX}/oracle/keys",
    f"{API_PREFIX}/reports",
    f"{API_PREFIX}/research",
    f"{API_PREFIX}/dispatch",
    f"{API_PREFIX}/agent-trust/demo",
)

#: Prefixes whose whole subtree is free (the oracle log runs one path per day).
FREE_TEMPLATE_PREFIXES = (f"{API_PREFIX}/oracle/log/",)

#: Free dashboards published at /free/dashboards.
FREE_DASHBOARD_SLUGS = ("macro-and-rates", "sanctions-and-freezes", "stablecoin-peg-and-rlusd")


def resolve(path_or_alias: str, **placeholders: str) -> str:
    """Turn an alias (``brief``) or a raw path into a catalog path.

    Path templates keep their ``{slug}`` placeholders; the URL builder fills
    them from the call's parameters.
    """
    text = (path_or_alias or "").strip()
    if not text:
        raise ValueError("empty resource")
    entry = RESOURCES.get(text)
    if entry is not None:
        text = str(entry["path"])
    if placeholders:
        for key, value in placeholders.items():
            text = text.replace("{" + key + "}", str(value))
    if text.startswith("http://") or text.startswith("https://"):
        return text
    if text.startswith(API_PREFIX):
        return text
    if text.startswith("/"):
        return text
    return f"{API_PREFIX}/{text.lstrip('/')}"


def apply_path_params(path: str, params: Optional[dict] = None):
    """Fill ``{slug}``-style path templates from ``params``.

    Returns ``(path, leftover_params)`` so the keys a template consumed are not
    also sent as a query string.
    """
    import re

    remaining = dict(params or {})
    for name in re.findall(r"\{(\w+)\}", path):
        if name in remaining:
            path = path.replace("{" + name + "}", str(remaining.pop(name)))
    if "{" in path:
        raise ValueError(f"resource template needs a value: {path}")
    return path, remaining


def is_free(path: str) -> bool:
    """True when the path is on the documented free list.

    Exact matches only: ``/reports`` is free but ``/reports/digest`` is priced,
    so a prefix test would quietly turn a paid call into an "unexpected" one.
    """
    clean = path.split("?", 1)[0].rstrip("/")
    if clean in FREE_PATHS:
        return True
    for prefix in FREE_TEMPLATE_PREFIXES:
        if clean.startswith(prefix) and len(clean) > len(prefix):
            return True
    for slug in FREE_DASHBOARD_SLUGS:
        if clean == f"{API_PREFIX}/free/dashboards/{slug}":
            return True
    return False


def known_price(path: str) -> Optional[str]:
    clean = path.split("?", 1)[0].rstrip("/")
    for entry in RESOURCES.values():
        template = str(entry["path"])
        if template == clean:
            return str(entry["price"])
        if "{" in template:
            head, _, tail = template.partition("{")
            tail = tail.partition("}")[2]
            if clean.startswith(head) and clean.endswith(tail) and len(clean) > len(head) + len(tail):
                return str(entry["price"])
    return None


def aliases() -> List[str]:
    return sorted(RESOURCES)


def free_aliases() -> Iterable[str]:
    return [name for name, entry in RESOURCES.items() if entry["price"] == "free"]

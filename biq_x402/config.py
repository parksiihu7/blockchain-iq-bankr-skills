"""Settings for the x402 client: environment variables, with a plain ``.env`` fallback.

No third-party dotenv: the file format is simple enough to read here, and a
clone of this repository has to run on a bare ``python3``.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Mapping, Optional

from .crypto import secp256k1
from .errors import ConfigError

DEFAULT_BASE_URL = "https://www.blockchainiq.co"
API_PREFIX = "/api/x402/v1"
USER_AGENT = "biq-x402-client/1.0 (Blockchain IQ x402 v2)"

# Friendly network names -> CAIP-2 identifiers.
NETWORKS = {
    "base": "eip155:8453",
    "polygon": "eip155:137",
    "base-sepolia": "eip155:84532",
}
NETWORK_LABELS = {value: key for key, value in NETWORKS.items()}
# Networks this client can sign. The `exact` scheme on Solana needs ed25519 and a
# different payload; refusing it clearly beats signing something wrong.
EVM_NETWORKS = set(NETWORKS.values())

# USDC, per network, with the EIP-712 domain used by the token contract.
USDC = {
    "eip155:8453": {
        "address": "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913",
        "symbol": "USDC",
        "decimals": 6,
        "name": "USD Coin",
        "version": "2",
    },
    "eip155:137": {
        "address": "0x3c499c542cEF5E3811e1192ce70d8cC03d5c3359",
        "symbol": "USDC",
        "decimals": 6,
        "name": "USD Coin",
        "version": "2",
    },
    "eip155:84532": {
        "address": "0x036CbD53842c5426634e7929541eC2318f3dCF7e",
        "symbol": "USDC",
        "decimals": 6,
        "name": "USDC",
        "version": "2",
    },
}


def _read_dotenv(path: Path) -> Dict[str, str]:
    values: Dict[str, str] = {}
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return values
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        if key.startswith("export "):
            key = key[len("export "):].strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        elif " #" in value:
            value = value.split(" #", 1)[0].strip()
        values[key] = value
    return values


def _as_float(value: Optional[str], default: float, name: str) -> float:
    if value is None or value.strip() == "":
        return default
    try:
        return float(value)
    except ValueError:
        raise ConfigError(f"{name} must be a number, got {value!r}")


def _as_int(value: Optional[str], default: int, name: str) -> int:
    if value is None or value.strip() == "":
        return default
    try:
        return int(value)
    except ValueError:
        raise ConfigError(f"{name} must be an integer, got {value!r}")


@dataclass(frozen=True)
class Settings:
    base_url: str = DEFAULT_BASE_URL
    network: str = "base"
    private_key: Optional[int] = None
    key_source: str = ""
    max_spend_usd: float = 0.05
    max_price_usd: float = 0.05
    timeout: float = 20.0
    retries: int = 2
    ledger_path: Path = field(default_factory=lambda: Path(".biq-spend.jsonl"))
    user_agent: str = USER_AGENT
    env: Mapping[str, str] = field(default_factory=dict, repr=False)

    @property
    def caip2(self) -> str:
        return NETWORKS[self.network]

    @property
    def api_root(self) -> str:
        return self.base_url.rstrip("/") + API_PREFIX

    @property
    def payer_address(self) -> Optional[str]:
        if self.private_key is None:
            return None
        return secp256k1.private_key_to_address(self.private_key)

    @property
    def wallet_ready(self) -> bool:
        return self.private_key is not None


def load_settings(env: Optional[Mapping[str, str]] = None, *, dotenv: Optional[Path] = None,
                  overrides: Optional[Mapping[str, object]] = None) -> Settings:
    """Build settings from the process environment (and ``.env`` as a fallback)."""
    base_env: Dict[str, str] = dict(os.environ)
    env_file = dotenv if dotenv is not None else Path(".env")
    for key, value in _read_dotenv(env_file).items():
        base_env.setdefault(key, value)
    if env:
        base_env.update({k: v for k, v in env.items() if v is not None})

    network = (base_env.get("BIQ_NETWORK") or "base").strip().lower()
    if network not in NETWORKS:
        raise ConfigError(
            f"BIQ_NETWORK must be one of {', '.join(sorted(NETWORKS))}; got {network!r}"
        )

    private_key = None
    key_source = ""
    raw_key = (base_env.get("BIQ_PRIVATE_KEY") or "").strip()
    if raw_key:
        private_key = secp256k1.parse_private_key(raw_key)
        key_source = "BIQ_PRIVATE_KEY"
    else:
        key_file = (base_env.get("BIQ_KEY_FILE") or "").strip()
        if key_file:
            path = Path(key_file).expanduser()
            try:
                text = path.read_text(encoding="utf-8").strip()
            except OSError as exc:
                raise ConfigError(f"BIQ_KEY_FILE could not be read: {exc}")
            private_key = secp256k1.parse_private_key(text)
            key_source = f"BIQ_KEY_FILE ({path.name})"
            try:
                mode = path.stat().st_mode & 0o777
                if mode & 0o077:
                    import sys

                    print(
                        f"warning: {path.name} is readable by other users (mode {mode:o}); "
                        "chmod 600 it",
                        file=sys.stderr,
                    )
            except OSError:
                pass

    ledger_raw = (base_env.get("BIQ_LEDGER_PATH") or "").strip()
    settings = Settings(
        base_url=(base_env.get("BIQ_BASE_URL") or DEFAULT_BASE_URL).strip(),
        network=network,
        private_key=private_key,
        key_source=key_source,
        max_spend_usd=_as_float(base_env.get("BIQ_MAX_SPEND_USD"), 0.05, "BIQ_MAX_SPEND_USD"),
        max_price_usd=_as_float(base_env.get("BIQ_MAX_PRICE_USD"), 0.05, "BIQ_MAX_PRICE_USD"),
        timeout=_as_float(base_env.get("BIQ_TIMEOUT_SECONDS"), 20.0, "BIQ_TIMEOUT_SECONDS"),
        retries=_as_int(base_env.get("BIQ_RETRIES"), 2, "BIQ_RETRIES"),
        ledger_path=Path(ledger_raw) if ledger_raw else Path(".biq-spend.jsonl"),
        user_agent=(base_env.get("BIQ_USER_AGENT") or USER_AGENT).strip(),
        env=base_env,
    )
    if overrides:
        changes = {k: v for k, v in overrides.items() if v is not None}
        if "network" in changes and changes["network"] not in NETWORKS:
            raise ConfigError(f"unknown network {changes['network']!r}")
        if "max_spend_usd" in changes:
            changes["max_spend_usd"] = float(changes["max_spend_usd"])
        if "max_price_usd" in changes:
            changes["max_price_usd"] = float(changes["max_price_usd"])
        if "timeout" in changes:
            changes["timeout"] = float(changes["timeout"])
        if "ledger_path" in changes:
            changes["ledger_path"] = Path(str(changes["ledger_path"]))
        import dataclasses

        settings = dataclasses.replace(settings, **changes)
    return settings

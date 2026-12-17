"""``python3 -m biq_x402 ...`` is the same as ``biq ...``."""

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())

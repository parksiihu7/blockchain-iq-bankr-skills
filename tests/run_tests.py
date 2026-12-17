#!/usr/bin/env python3
"""Run the test suite.

    python3 tests/run_tests.py              # offline unit tests (no network)
    python3 tests/run_tests.py --live       # also hit the free Blockchain IQ endpoints
    BIQ_LIVE_VERIFY=1 python3 tests/run_tests.py --live
                                            # also send ONE signed payment from a
                                            # throwaway key (cannot spend; proves the
                                            # handshake against the real server)

Exit code 0 means every test passed (or the live ones were skipped).
"""

from __future__ import annotations

import argparse
import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
TESTS = Path(__file__).resolve().parent
if str(TESTS) not in sys.path:
    sys.path.insert(0, str(TESTS))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Run the biq_x402 test suite")
    parser.add_argument("--live", action="store_true",
                        help="include tests that call the real free endpoints")
    parser.add_argument("--verbose", "-v", action="store_true")
    parser.add_argument("pattern", nargs="?", default="", help="test file or name filter")
    args = parser.parse_args(argv)

    if args.live:
        os.environ["BIQ_LIVE"] = "1"
    else:
        os.environ.pop("BIQ_LIVE", None)

    loader = unittest.TestLoader()
    start = TESTS
    suite = loader.discover(str(start), pattern="test_*.py", top_level_dir=str(start))
    if args.pattern:
        suite = loader.discover(str(start), pattern=f"*{args.pattern}*.py", top_level_dir=str(start))
    runner = unittest.TextTestRunner(verbosity=2 if args.verbose else 1)
    result = runner.run(suite)
    print()
    print(f"ran {result.testsRun} tests: {len(result.failures)} failures, "
          f"{len(result.errors)} errors, {len(result.skipped)} skipped")
    if not args.live:
        print("(live tests skipped; add --live to call the real free endpoints)")
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())

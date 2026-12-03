#!/usr/bin/env python3
"""Verify R1g seeds against the actual completed 50-bot settlement report."""
from __future__ import annotations

import argparse
import json
import sys

from arena50.r1g_audit import verify_r1g_artifacts


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", required=True, help="completed R1g settlement JSON")
    parser.add_argument("--seeds", required=True, help="R1g seed JSON generated from that report")
    args = parser.parse_args()
    try:
        result = verify_r1g_artifacts(args.report, args.seeds)
    except (OSError, TypeError, ValueError) as exc:
        print(f"R1g source verification FAILED: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

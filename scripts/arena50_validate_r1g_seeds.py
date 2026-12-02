#!/usr/bin/env python3
"""Validate the supplied R1g seed file and print the derived opening bracket."""
from __future__ import annotations

import argparse
import json
import sys

from arena50.seeding import load_r1g_seed_file


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "seed_file",
        nargs="?",
        default="data/arena50/seeding/r1g-seeds.json",
        help="actual source-derived R1g seed JSON",
    )
    args = parser.parse_args()
    try:
        result = load_r1g_seed_file(args.seed_file)
    except (OSError, ValueError) as exc:
        print(f"R1g seed validation FAILED: {exc}", file=sys.stderr)
        return 2

    print(json.dumps({
        "status": "VALIDATED",
        "source_round": result["source_round"],
        "source_artifact": result["source_artifact"],
        "source_file": result["source_file"],
        "source_file_sha256": result["source_file_sha256"],
        "ranking_sha256": result["ranking_sha256"],
        "seed_count": result["seed_count"],
        "bye_count": result["bracket"]["bye_count"],
        "opening_match_count": result["bracket"]["match_count"],
        "advancing_slots": result["bracket"]["advancing_slots"],
        "bracket": result["bracket"],
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

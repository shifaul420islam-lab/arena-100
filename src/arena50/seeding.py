"""Strict importer for the accepted R1g ranking artifact.

The importer validates source identity and the complete 1..50 rank table. It
never derives, guesses, or fills missing ranks from catalog order.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from .bracket import build_opening_round_bracket


def validate_r1g_seed_payload(payload: Any) -> dict:
    """Validate a source-labelled R1g JSON payload and return its bracket."""
    if not isinstance(payload, dict):
        raise ValueError("R1g seed artifact must be a JSON object")
    if payload.get("source_round") != "R1g":
        raise ValueError("Seed artifact source_round must be exactly R1g")
    source = payload.get("source_artifact")
    if not isinstance(source, str) or not source.strip():
        raise ValueError("Seed artifact must identify its original R1g source")
    rankings = payload.get("rankings")
    if not isinstance(rankings, list) or len(rankings) != 50:
        raise ValueError("R1g rankings must contain exactly 50 ranked records")

    by_rank: dict[int, str] = {}
    seen_ids: set[str] = set()
    for row in rankings:
        if not isinstance(row, dict):
            raise ValueError("Every R1g ranking row must be an object")
        rank = row.get("rank")
        bot_id = row.get("bot_id")
        if not isinstance(rank, int) or isinstance(rank, bool) or not 1 <= rank <= 50:
            raise ValueError("Every R1g rank must be an integer from 1 through 50")
        if rank in by_rank:
            raise ValueError(f"Duplicate R1g rank: {rank}")
        if not isinstance(bot_id, str) or not bot_id.strip():
            raise ValueError("Every R1g row must contain a non-empty bot_id")
        if bot_id in seen_ids:
            raise ValueError(f"Duplicate R1g bot_id: {bot_id}")
        by_rank[rank] = bot_id
        seen_ids.add(bot_id)

    expected_ranks = set(range(1, 51))
    if set(by_rank) != expected_ranks:
        missing = sorted(expected_ranks - set(by_rank))
        raise ValueError(f"R1g ranks must be continuous 1..50; missing={missing}")
    ordered_ids = [by_rank[rank] for rank in range(1, 51)]
    # The bracket builder performs the exact canonical-catalog membership check.
    bracket = build_opening_round_bracket(ordered_ids)
    canonical_rankings = json.dumps(
        [{"rank": rank, "bot_id": by_rank[rank]} for rank in range(1, 51)],
        sort_keys=True, separators=(",", ":"), ensure_ascii=False,
    )
    return {
        "source_round": "R1g",
        "ranking_sha256": hashlib.sha256(canonical_rankings.encode("utf-8")).hexdigest(),
        "source_artifact": source.strip(),
        "seed_count": len(ordered_ids),
        "seeded_bot_ids": ordered_ids,
        "bracket": bracket,
    }


def load_r1g_seed_file(path: str | Path) -> dict:
    """Load and validate a JSON seed artifact from disk."""
    seed_path = Path(path)
    try:
        raw_bytes = seed_path.read_bytes()
        payload = json.loads(raw_bytes.decode("utf-8"))
    except FileNotFoundError as exc:
        raise ValueError(f"R1g seed artifact not found: {seed_path}") from exc
    except json.JSONDecodeError as exc:
        raise ValueError(f"R1g seed artifact is not valid JSON: {exc}") from exc
    result = validate_r1g_seed_payload(payload)
    result["source_file"] = str(seed_path)
    result["source_file_sha256"] = hashlib.sha256(raw_bytes).hexdigest()
    return result

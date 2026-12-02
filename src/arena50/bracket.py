"""Deterministic 50-competitor opening bracket seeded from accepted R1g results."""
from collections.abc import Sequence

from .config import FIRST_ROUND_BYES, FIRST_ROUND_MATCHES


def build_opening_round_bracket(seeded_bot_ids: Sequence[str]) -> dict:
    """Build 18 matches and 14 byes from 50 bot IDs ordered by R1g seed.

    Seeds 1-14 receive byes. Seeds 15-50 play high-vs-low (15 vs 50,
    16 vs 49, ... 32 vs 33). Every bot remains subject to the per-round
    trading and qualification requirements, including bye recipients.
    """
    ids = list(seeded_bot_ids)
    if len(ids) != 50:
        raise ValueError("Opening bracket requires exactly 50 seeded competitors")
    if any(not isinstance(bot_id, str) or not bot_id.strip() for bot_id in ids):
        raise ValueError("Every seed must have a non-empty bot ID")
    if len(set(ids)) != 50:
        raise ValueError("Opening bracket bot IDs must be unique")

    byes = [
        {"seed": seed, "bot_id": ids[seed - 1]}
        for seed in range(1, FIRST_ROUND_BYES + 1)
    ]
    matches = []
    for offset in range(FIRST_ROUND_MATCHES):
        seed_a = FIRST_ROUND_BYES + 1 + offset
        seed_b = 50 - offset
        matches.append({
            "match_id": f"R2a-M{offset + 1:02d}",
            "seed_a": seed_a,
            "bot_a": ids[seed_a - 1],
            "seed_b": seed_b,
            "bot_b": ids[seed_b - 1],
        })
    if len(byes) + 2 * len(matches) != 50:
        raise AssertionError("Opening bracket does not account for all 50 competitors")
    if len(byes) + len(matches) != 32:
        raise AssertionError("Opening bracket must produce 32 advancing slots")
    return {
        "round_id": "R2a",
        "entrant_count": 50,
        "bye_count": len(byes),
        "match_count": len(matches),
        "advancing_slots": 32,
        "byes": byes,
        "matches": matches,
        "bye_participation_required": True,
        "all_competitors_trade_each_round": True,
    }

"""Deterministic 50-competitor opening bracket seeded from accepted R1g results."""
from collections.abc import Sequence

from .config import FIRST_ROUND_BYES, FIRST_ROUND_MATCHES
from .catalog import BOT_BY_ID
from .scoring import decide_match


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
    if set(ids) != set(BOT_BY_ID):
        missing = sorted(set(BOT_BY_ID) - set(ids))
        unknown = sorted(set(ids) - set(BOT_BY_ID))
        raise ValueError(
            f"R1g seed order must contain the exact ARENA 50 catalog; "
            f"missing={missing}, unknown={unknown}"
        )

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

def build_subsequent_round_bracket(round_id: str, advancing_competitors: Sequence[dict]) -> dict:
    """Pair an even field by carried-forward seed, highest against lowest."""
    from .config import KNOCKOUT_ROUNDS

    if round_id not in KNOCKOUT_ROUNDS[1:]:
        raise ValueError("Subsequent bracket requires R3a through R7b")
    expected = {"R3a": 32, "R4a": 16, "R5a": 8, "R6a": 4, "R7b": 2}[round_id]
    competitors = list(advancing_competitors)
    if len(competitors) != expected:
        raise ValueError(f"{round_id} requires exactly {expected} advancing competitors")
    normalized = []
    for item in competitors:
        if not isinstance(item, dict):
            raise ValueError("Advancing competitors must be mappings")
        bot_id = item.get("bot_id")
        seed = item.get("seed")
        if not isinstance(bot_id, str) or not bot_id.strip():
            raise ValueError("Every advancing competitor needs a bot ID")
        if not isinstance(seed, int) or isinstance(seed, bool) or seed < 1:
            raise ValueError("Every advancing competitor needs a positive integer seed")
        normalized.append({"bot_id": bot_id, "seed": seed})
    if len({item["bot_id"] for item in normalized}) != expected:
        raise ValueError("Advancing competitor IDs must be unique")
    if len({item["seed"] for item in normalized}) != expected:
        raise ValueError("Advancing seeds must be unique")
    if any(item["bot_id"] not in BOT_BY_ID for item in normalized):
        raise ValueError("Advancing competitors must be canonical ARENA 50 bots")
    normalized.sort(key=lambda item: item["seed"])
    matches = []
    half = expected // 2
    for offset in range(half):
        high = normalized[offset]
        low = normalized[-(offset + 1)]
        matches.append({
            "match_id": f"{round_id}-M{offset + 1:02d}",
            "seed_a": high["seed"],
            "bot_a": high["bot_id"],
            "seed_b": low["seed"],
            "bot_b": low["bot_id"],
        })
    return {
        "round_id": round_id,
        "entrant_count": expected,
        "match_count": half,
        "matches": matches,
        "seed_ordering": "carried_forward_from_R1g",
    }


def _validate_round_results(results: dict) -> None:
    """Require one settled result for every competitor, including eliminated bots."""
    if not isinstance(results, dict) or set(results) != set(BOT_BY_ID):
        raise ValueError("Every round must contain settled results for all 50 ARENA 50 bots")
    seeds = []
    for bot_id, result in results.items():
        if getattr(result, "bot_id", None) != bot_id:
            raise ValueError("Round result key and bot ID do not match")
        seed = getattr(result, "seed", None)
        if not isinstance(seed, int) or isinstance(seed, bool):
            raise ValueError("Every round result must carry its verified R1g seed")
        seeds.append(seed)
        if not isinstance(getattr(result, "qualified", None), bool):
            raise ValueError("Every round result must include qualification status")
        if not isinstance(getattr(result, "pnl_usd", None), (int, float)):
            raise ValueError("Every round result must include numeric net P&L")
    if set(seeds) != set(range(1, 51)):
        raise ValueError("Every round must preserve the unique verified seed ranks 1 through 50")


def resolve_opening_round(bracket: dict, results: dict) -> dict:
    """Resolve R2a only from all-50 settled results; bye recipients must qualify too."""
    _validate_round_results(results)
    if bracket.get("round_id") != "R2a" or bracket.get("entrant_count") != 50:
        raise ValueError("Opening-round resolver requires the canonical R2a bracket")
    advancing = []
    eliminated = []
    unresolved = []
    bye_outcomes = []
    for bye in bracket.get("byes", []):
        bot_id, seed = bye["bot_id"], bye["seed"]
        result = results[bot_id]
        if result.seed != seed:
            raise ValueError("R2a bye seed does not match verified R1g seed")
        if result.qualified:
            advancing.append({"bot_id": bot_id, "seed": seed, "route": "BYE"})
            bye_outcomes.append({"bot_id": bot_id, "seed": seed, "status": "ADVANCED_BYE"})
        else:
            eliminated.append(bot_id)
            bye_outcomes.append({"bot_id": bot_id, "seed": seed, "status": "FORFEIT_PARTICIPATION_FLOOR"})
    match_outcomes = []
    for match in bracket.get("matches", []):
        a, b = results[match["bot_a"]], results[match["bot_b"]]
        if a.seed != match["seed_a"] or b.seed != match["seed_b"]:
            raise ValueError("R2a match seed does not match verified R1g seed")
        decision = decide_match(a, b, "R2a")
        match_outcomes.append({
            "match_id": match["match_id"], "bot_a": a.bot_id, "bot_b": b.bot_id,
            "winner_id": decision.winner_id, "loser_id": decision.loser_id,
            "reason": decision.reason,
        })
        if decision.winner_id is None:
            unresolved.append(match["match_id"])
        else:
            winner = results[decision.winner_id]
            advancing.append({"bot_id": winner.bot_id, "seed": winner.seed, "route": "MATCH_WIN"})
            eliminated.append(decision.loser_id)
    advancing.sort(key=lambda row: row["seed"])
    return {
        "round_id": "R2a",
        "advancing_competitors": advancing,
        "eliminated_bot_ids": sorted(eliminated),
        "bye_outcomes": bye_outcomes,
        "match_outcomes": match_outcomes,
        "unresolved_matches": unresolved,
        "advancing_count": len(advancing),
        "ready_for_R3a": len(advancing) == 32 and not unresolved,
    }


def resolve_subsequent_round(bracket: dict, results: dict) -> dict:
    """Resolve R3a–R7b from settled match P&L and qualification, never randomness."""
    _validate_round_results(results)
    round_id = bracket.get("round_id")
    expected = {"R3a": 32, "R4a": 16, "R5a": 8, "R6a": 4, "R7b": 2}.get(round_id)
    if expected is None or bracket.get("entrant_count") != expected:
        raise ValueError("Subsequent-round resolver received an invalid bracket")
    advancing = []
    eliminated = []
    unresolved = []
    outcomes = []
    for match in bracket.get("matches", []):
        a, b = results[match["bot_a"]], results[match["bot_b"]]
        if a.seed != match["seed_a"] or b.seed != match["seed_b"]:
            raise ValueError("Match seed does not match verified R1g seed")
        decision = decide_match(a, b, round_id)
        outcomes.append({
            "match_id": match["match_id"], "bot_a": a.bot_id, "bot_b": b.bot_id,
            "winner_id": decision.winner_id, "loser_id": decision.loser_id,
            "reason": decision.reason,
        })
        if decision.winner_id is None:
            unresolved.append(match["match_id"])
        else:
            winner = results[decision.winner_id]
            advancing.append({"bot_id": winner.bot_id, "seed": winner.seed})
            eliminated.append(decision.loser_id)
    advancing.sort(key=lambda row: row["seed"])
    target = expected // 2
    return {
        "round_id": round_id,
        "advancing_competitors": advancing,
        "eliminated_bot_ids": sorted(eliminated),
        "match_outcomes": outcomes,
        "unresolved_matches": unresolved,
        "advancing_count": len(advancing),
        "ready_for_next_round": len(advancing) == target and not unresolved,
    }

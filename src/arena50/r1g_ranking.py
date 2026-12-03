"""Build an R1g seed order only from a completed, audited live paper settlement."""
from __future__ import annotations

from typing import Any

from .catalog import BOT_CATALOG
from .seeding import validate_r1g_seed_payload


def build_r1g_seed_payload(settlement: Any, source_artifact: str) -> dict[str, Any]:
    """Rank all 50 bots from actual R1g settlement metrics; never synthesize results.

    Qualified bots rank ahead of unqualified bots. Within each group, higher
    realized round P&L ranks first, followed by more completed round trips,
    higher cumulative buys, higher dollar-minute exposure, then canonical bot
    ID as a deterministic final tie-break.
    """
    if getattr(settlement, "round_id", None) != "R1g":
        raise ValueError("R1g seeds can only be generated from an R1g settlement")
    if not isinstance(source_artifact, str) or not source_artifact.strip():
        raise ValueError("R1g source artifact reference is required")

    rows = list(getattr(settlement, "bot_results", ()))
    expected = {spec.bot_id for spec in BOT_CATALOG}
    if len(rows) != 50 or {getattr(row, "bot_id", None) for row in rows} != expected:
        raise ValueError("R1g settlement must contain exactly the canonical 50 bots")

    if not any(bool(row.qualified) for row in rows):
        raise ValueError("R1g has no qualified competitors; official seed rankings cannot be generated")

    def key(row: Any) -> tuple[Any, ...]:
        summary = row.summary
        return (
            not bool(row.qualified),
            -float(row.pnl_usd),
            -int(summary.get("completed_round_trips", 0)),
            -float(summary.get("cumulative_buys_usd", 0.0)),
            -float(summary.get("dollar_minutes", 0.0)),
            str(row.bot_id),
        )

    ordered = sorted(rows, key=key)
    payload = {
        "source_round": "R1g",
        "source_artifact": source_artifact.strip(),
        "ranking_method": (
            "qualified first; net round P&L descending; completed round trips "
            "descending; cumulative buys descending; dollar-minutes descending; "
            "canonical bot ID ascending"
        ),
        "rankings": [
            {"rank": rank, "bot_id": row.bot_id}
            for rank, row in enumerate(ordered, 1)
        ],
    }
    # Reuse the strict seed validator so catalog membership and rank uniqueness
    # are checked before this artifact can be accepted by knockout startup.
    validate_r1g_seed_payload(payload)
    return payload

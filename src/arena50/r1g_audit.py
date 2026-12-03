"""Cross-check an R1g seed file against its actual completed settlement report."""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

from .catalog import BOT_CATALOG
from .seeding import validate_r1g_seed_payload

RANKING_METHOD = (
    "qualified first; net round P&L descending; completed round trips "
    "descending; cumulative buys descending; dollar-minutes descending; "
    "canonical bot ID ascending"
)


def _read_json(path: str | Path) -> dict[str, Any]:
    try:
        value = json.loads(Path(path).read_text(encoding="utf-8"))
    except OSError as exc:
        raise ValueError(f"R1g audit file cannot be read: {path}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise ValueError(f"R1g audit file is not valid JSON: {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise ValueError(f"R1g audit file must contain a JSON object: {path}")
    return value


def verify_r1g_artifacts(report_path: str | Path, seed_path: str | Path) -> dict[str, Any]:
    """Prove the seed order matches all 50 rows in the completed R1g report."""
    report = _read_json(report_path)
    seeds = _read_json(seed_path)

    if report.get("round_id") != "R1g":
        raise ValueError("Settlement report round_id must be exactly R1g")
    if report.get("schema_version") != 1:
        raise ValueError("Unsupported R1g settlement report schema")
    if not isinstance(report.get("tick_count"), int) or report["tick_count"] < 2:
        raise ValueError("R1g report must contain at least two accepted live observations")
    ledger = report.get("ledger")
    if not isinstance(ledger, dict) or ledger.get("integrity") != "PASS":
        raise ValueError("R1g report ledger integrity must be PASS")
    events = ledger.get("events")
    if not isinstance(events, list) or not events:
        raise ValueError("R1g report must include its non-empty audit ledger")
    if ledger.get("event_count") != len(events):
        raise ValueError("R1g report ledger event_count does not match its events")
    if ledger.get("final_hash") != events[-1].get("event_hash"):
        raise ValueError("R1g report ledger final hash does not match its final event")

    rows = report.get("bot_results")
    expected_ids = {spec.bot_id for spec in BOT_CATALOG}
    if not isinstance(rows, list) or len(rows) != 50:
        raise ValueError("R1g report must contain exactly 50 bot result rows")
    ids = [row.get("bot_id") if isinstance(row, dict) else None for row in rows]
    if set(ids) != expected_ids or len(set(ids)) != 50:
        raise ValueError("R1g report must contain each canonical ARENA 50 bot exactly once")

    normalized = []
    qualified_count = 0
    for row in rows:
        if not isinstance(row.get("qualified"), bool):
            raise ValueError(f"R1g result for {row['bot_id']} has no boolean qualification")
        summary = row.get("summary")
        if not isinstance(summary, dict):
            raise ValueError(f"R1g result for {row['bot_id']} has no summary")
        pnl = row.get("round_pnl_usd")
        trips = summary.get("completed_round_trips")
        buys = summary.get("cumulative_buys_usd")
        exposure = summary.get("dollar_minutes")
        if not isinstance(pnl, (int, float)) or isinstance(pnl, bool) or not math.isfinite(pnl):
            raise ValueError(f"R1g result for {row['bot_id']} has invalid net P&L")
        if not isinstance(trips, int) or isinstance(trips, bool) or trips < 0:
            raise ValueError(f"R1g result for {row['bot_id']} has invalid completed round trips")
        if any(not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v) or v < 0
               for v in (buys, exposure)):
            raise ValueError(f"R1g result for {row['bot_id']} has invalid participation metrics")
        qualified_count += int(row["qualified"])
        normalized.append({
            "bot_id": row["bot_id"],
            "qualified": row["qualified"],
            "pnl": float(pnl),
            "trips": trips,
            "buys": float(buys),
            "exposure": float(exposure),
        })
    if qualified_count == 0:
        raise ValueError("R1g has no qualified competitors; official seed rankings cannot be accepted")

    normalized.sort(key=lambda row: (
        not row["qualified"], -row["pnl"], -row["trips"],
        -row["buys"], -row["exposure"], row["bot_id"],
    ))
    expected_rankings = [
        {"rank": rank, "bot_id": row["bot_id"]}
        for rank, row in enumerate(normalized, 1)
    ]

    if seeds.get("source_round") != "R1g":
        raise ValueError("Seed file source_round must be exactly R1g")
    if seeds.get("source_artifact") != Path(report_path).name:
        raise ValueError("Seed source_artifact must identify the exact R1g settlement report filename")
    if seeds.get("ranking_method") != RANKING_METHOD:
        raise ValueError("Seed ranking_method does not match the official R1g ranking rule")
    if seeds.get("rankings") != expected_rankings:
        for expected, actual in zip(expected_rankings, seeds.get("rankings", [])):
            if expected != actual:
                raise ValueError(
                    f"R1g seed mismatch at rank {expected['rank']}: "
                    f"expected {expected['bot_id']}, got "
                    f"{actual.get('bot_id') if isinstance(actual, dict) else actual}"
                )
        raise ValueError("R1g seed file does not exactly match the 50-row settlement ranking")

    validated = validate_r1g_seed_payload(seeds)
    return {
        "status": "VERIFIED",
        "round_id": "R1g",
        "bot_count": 50,
        "qualified_bots": qualified_count,
        "tick_count": report["tick_count"],
        "seed_count": validated["seed_count"],
        "ranking_sha256": validated["ranking_sha256"],
        "report_file": str(report_path),
        "seed_file": str(seed_path),
        "ledger_event_count": len(events),
    }

"""Serialize completed ARENA 50 paper rounds for audit and dashboard ingestion."""
from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path
from typing import Any

from .ledger import RoundLedger
from .round_runner import RoundSettlement, Arena50RoundSession
from .bracket import build_opening_round_bracket, resolve_opening_round
from .scoring import CompetitorResult


def build_round_bundle(
    session: Arena50RoundSession,
    settlement: RoundSettlement,
) -> dict[str, Any]:
    if not session.settled or settlement.round_id != session.round_id:
        raise ValueError("Only the matching, fully settled round can be exported")
    ledger_text = session.ledger.to_jsonl()
    valid, message = RoundLedger.verify_jsonl(ledger_text)
    if not valid:
        raise ValueError(f"Refusing to export an invalid ledger: {message}")

    quote_observations: dict[tuple[str, str], dict[str, Any]] = {}
    for event in session.ledger.events:
        payload = event.get("payload", {})
        observations = payload.get("quote_observations", [])
        if event.get("event_type") == "ROUND_SETTLEMENT":
            observations = payload.get("final_quote_observations", [])
        for observation in observations:
            quote_observations[(event["timestamp"], observation["symbol"])] = observation

    bot_results = []
    trades = []
    for result in settlement.bot_results:
        account = session.accounts[result.bot_id]
        bot_results.append({
            "bot_id": result.bot_id,
            "seed": result.seed,
            "round_pnl_usd": result.pnl_usd,
            "round_id": settlement.round_id,
            "summary": result.summary,
            "qualified": result.qualified,
            "qualification_reasons": list(result.qualification_reasons),
        })
        for trade in account.trades:
            quote_observation = quote_observations.get((trade.timestamp, trade.symbol))
            if quote_observation is None:
                raise ValueError(
                    "Trade is missing its timestamp-matched quote provenance: "
                    f"{trade.timestamp} {trade.symbol}"
                )
            trades.append({
                "timestamp_utc": trade.timestamp,
                "round_id": trade.round_id if hasattr(trade, "round_id") else settlement.round_id,
                "bot_id": result.bot_id,
                "symbol": trade.symbol,
                "side": trade.side,
                "price": trade.price,
                "quantity": trade.quantity,
                "notional": trade.gross_usd,
                "fee": trade.fee_usd,
                "network_fee": trade.network_fee_usd,
                "slippage": 0.0,
                "realized_pnl": trade.realized_pnl_usd,
                "execution_class": "COMPETITOR",
                "execution_price_basis": "MODELED_AGGREGATED_ROUTE_REFERENCE",
                "quote_observation": quote_observation,
                "actual_trade_notional_usd": trade.gross_usd,
                "quote_notional_matches_trade": abs(
                    float(quote_observation["quote_notional_usd"]) - trade.gross_usd
                ) <= 1e-8,
                "reason": trade.reason,
                "trade_id": trade.trade_id,
            })
    bracket_resolution = None
    if session.round_id == "R2a" and session.seed_identity is not None:
        seeded_ids = session.seed_identity.get("seeded_bot_ids")
        if (not isinstance(seeded_ids, list) or len(seeded_ids) != 50
                or len(set(seeded_ids)) != 50
                or set(seeded_ids) != set(session.accounts)):
            raise ValueError("Cannot resolve R2a without the verified 50-bot R1g seed order")
        bracket = build_opening_round_bracket(seeded_ids)
        result_by_id = {
            row.bot_id: CompetitorResult(
                bot_id=row.bot_id,
                seed=row.seed,
                pnl_usd=row.pnl_usd,
                qualified=row.qualified,
                completed_round_trips=session.accounts[row.bot_id].completed_round_trips,
            )
            for row in settlement.bot_results
        }
        bracket_resolution = {
            "bracket": bracket,
            "resolution": resolve_opening_round(bracket, result_by_id),
        }

    return {
        "schema_version": 1,
        "tournament": "ARENA 50 · TOURNAMENT 03",
        "round_id": settlement.round_id,
        "seed_identity": session.seed_identity,
        "bracket_resolution": bracket_resolution,
        "started_at_utc": settlement.started_at,
        "settled_at_utc": settlement.settled_at,
        "tick_count": session.tick_count,
        "execution_model": {
            "type": "MODELED_AGGREGATED_ROUTE_REFERENCE",
            "quote_provider": "1inch aggregated token route",
            "quote_reference_notionals_usd": sorted({
                float(row["quote_notional_usd"]) for row in quote_observations.values()
            }),
            "quote_is_exact_for_each_bot_order": False,
            "quote_is_from_dexscreener_pool": False,
            "slippage_assumption": 0.0,
            "disclosure": (
                "Paper fills use the bid/ask from a fixed-size aggregated-route reference quote. "
                "A bot's actual order notional can differ, so this is not an exact-size fill quote "
                "and is not a quote from the DexScreener discovery pool. Slippage is set to zero "
                "by tournament rule; results are modeled paper outcomes, not executable fills."
            ),
        },
        "bot_results": bot_results,
        "trades": trades,
        "ledger": {
            "integrity": "PASS",
            "verification": message,
            "event_count": len(session.ledger.events),
            "final_hash": session.ledger.events[-1]["event_hash"],
            "events": session.ledger.events,
        },
    }


def export_round_bundle(
    session: Arena50RoundSession,
    settlement: RoundSettlement,
    output_dir: str | Path,
) -> dict[str, str]:
    bundle = build_round_bundle(session, settlement)
    target = Path(output_dir)
    target.mkdir(parents=True, exist_ok=True)
    round_path = target / f"{settlement.round_id}.json"
    trades_path = target / f"{settlement.round_id}-trades.json"
    ledger_path = target / f"{settlement.round_id}-ledger.jsonl"
    round_path.write_text(
        json.dumps(bundle, indent=2, sort_keys=True, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    trades_path.write_text(
        json.dumps(bundle["trades"], indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    ledger_path.write_text(session.ledger.to_jsonl(), encoding="utf-8")
    files = {
        "round_report": str(round_path),
        "trades": str(trades_path),
        "ledger": str(ledger_path),
    }
    if settlement.round_id == "R1g":
        from .r1g_ranking import build_r1g_seed_payload
        seed_payload = build_r1g_seed_payload(
            settlement, source_artifact=round_path.name
        )
        seed_path = target / "r1g-seeds.json"
        seed_path.write_text(
            json.dumps(seed_payload, indent=2, sort_keys=True, allow_nan=False) + "\\n",
            encoding="utf-8",
        )
        files["r1g_seeds"] = str(seed_path)
    return files

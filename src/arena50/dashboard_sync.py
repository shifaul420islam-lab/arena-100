"""Merge verified ARENA 50 round exports into the static Pages dashboard.

Only completed, hash-chain-verified official round bundles are accepted. Each
round starts from its own $100 account; cumulative P&L is the sum of round P&Ls,
never a compounded equity curve.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any

from .ledger import RoundLedger
from .bracket import build_opening_round_bracket, resolve_opening_round
from .scoring import CompetitorResult

OFFICIAL_SCOPE = ("R1g", "R2a", "R3a", "R4a", "R5a", "R6a", "R7b")
KNOCKOUT_ROUNDS = OFFICIAL_SCOPE[1:]


def _read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Cannot read JSON file {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise ValueError(f"{path} must contain a JSON object")
    return value


def _verify_embedded_ledger(bundle: dict[str, Any], round_id: str) -> str:
    ledger = bundle.get("ledger")
    if not isinstance(ledger, dict) or ledger.get("integrity") != "PASS":
        raise ValueError(f"{round_id}: ledger integrity is not PASS")
    events = ledger.get("events")
    if not isinstance(events, list) or not events:
        raise ValueError(f"{round_id}: embedded ledger events are missing")
    if any(event.get("round_id") != round_id for event in events):
        raise ValueError(f"{round_id}: embedded ledger contains a different round")
    content = "".join(
        json.dumps(event, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n"
        for event in events
    )
    valid, message = RoundLedger.verify_jsonl(content)
    if not valid:
        raise ValueError(f"{round_id}: embedded ledger verification failed: {message}")
    if ledger.get("event_count") != len(events):
        raise ValueError(f"{round_id}: ledger event count mismatch")
    if ledger.get("final_hash") != events[-1].get("event_hash"):
        raise ValueError(f"{round_id}: ledger final hash mismatch")
    return content


def _verify_trade_rows(bundle: dict[str, Any], round_id: str) -> None:
    events = bundle["ledger"]["events"]
    quote_map = {}
    ledger_trades = {}
    for event in events:
        payload = event.get("payload", {})
        if event.get("event_type") == "MARKET_TICK":
            for quote in payload.get("quote_observations", []):
                quote_map[(event["timestamp"], quote["symbol"])] = quote
        elif event.get("event_type") == "ROUND_SETTLEMENT":
            for quote in payload.get("final_quote_observations", []):
                quote_map[(event["timestamp"], quote["symbol"])] = quote
        elif event.get("event_type") == "PAPER_TRADE":
            trade = dict(payload)
            bot_id = trade.pop("bot_id", None)
            key = (str(bot_id), int(trade.get("trade_id", 0)))
            if key in ledger_trades:
                raise ValueError(f"{round_id}: duplicate paper trade in ledger")
            ledger_trades[key] = trade
    report_trades = {}
    for row in bundle.get("trades", []):
        key = (str(row.get("bot_id")), int(row.get("trade_id", 0)))
        if key in report_trades:
            raise ValueError(f"{round_id}: duplicate trade row in report")
        report_trades[key] = row
        source = ledger_trades.get(key)
        if source is None:
            raise ValueError(f"{round_id}: report trade is absent from the signed ledger")
        fields = (("symbol", "symbol"), ("side", "side"), ("price", "price"),
                  ("quantity", "quantity"), ("gross_usd", "notional"),
                  ("fee_usd", "fee"), ("network_fee_usd", "network_fee"),
                  ("realized_pnl_usd", "realized_pnl"), ("reason", "reason"))
        for source_field, report_field in fields:
            if source.get(source_field) != row.get(report_field):
                raise ValueError(f"{round_id}: trade {key} {report_field} differs from ledger")
        if source.get("timestamp") != row.get("timestamp_utc"):
            raise ValueError(f"{round_id}: trade timestamp differs from signed ledger")
        quote = quote_map.get((row.get("timestamp_utc"), str(row.get("symbol"))))
        if quote is None or row.get("quote_observation") != quote:
            raise ValueError(f"{round_id}: trade quote provenance differs from ledger")
        if row.get("execution_price_basis") != "MODELED_AGGREGATED_ROUTE_REFERENCE":
            raise ValueError(f"{round_id}: unsupported execution price basis")
        matches = abs(float(quote["quote_notional_usd"]) - float(row["notional"])) <= 1e-8
        if row.get("quote_notional_matches_trade") is not matches:
            raise ValueError(f"{round_id}: quote-size match flag is inconsistent")
    if set(report_trades) != set(ledger_trades):
        raise ValueError(f"{round_id}: report trade rows do not match ledger trade events")
    if ledger_trades:
        model = bundle.get("execution_model", {})
        if (model.get("type") != "MODELED_AGGREGATED_ROUTE_REFERENCE"
                or model.get("quote_is_exact_for_each_bot_order") is not False
                or model.get("quote_is_from_dexscreener_pool") is not False):
            raise ValueError(f"{round_id}: execution model disclosure is invalid")

def _verify_seed_identity(bundle: dict[str, Any], known_bot_ids: set[str]) -> None:
    identity = bundle.get("seed_identity")
    required = {"source_round", "source_artifact", "ranking_sha256",
                "source_file", "source_file_sha256", "seeded_bot_ids"}
    if not isinstance(identity, dict) or set(identity) != required:
        raise ValueError("R1g seed identity is missing or malformed")
    if identity.get("source_round") != "R1g":
        raise ValueError("R1g seed identity has the wrong source round")
    for field in ("source_artifact", "source_file"):
        if not isinstance(identity.get(field), str) or not identity[field].strip():
            raise ValueError(f"R1g seed identity {field} is invalid")
    for field in ("ranking_sha256", "source_file_sha256"):
        value = identity.get(field)
        if (not isinstance(value, str) or len(value) != 64
                or any(ch not in "0123456789abcdef" for ch in value)):
            raise ValueError(f"R1g seed identity {field} is invalid")
    seeded_ids = identity.get("seeded_bot_ids")
    if (not isinstance(seeded_ids, list) or len(seeded_ids) != 50
            or any(not isinstance(bot_id, str) for bot_id in seeded_ids)
            or len(set(seeded_ids)) != 50 or set(seeded_ids) != known_bot_ids):
        raise ValueError("R1g seeded bot order does not match the 50-bot catalog")
    canonical = json.dumps(
        [{"rank": rank, "bot_id": bot_id} for rank, bot_id in enumerate(seeded_ids, 1)],
        sort_keys=True, separators=(",", ":"), ensure_ascii=False,
    )
    expected = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    if identity["ranking_sha256"] != expected:
        raise ValueError("R1g ranking fingerprint does not match the seeded bot order")


def _verify_r2a_bracket_resolution(bundle: dict[str, Any], known_bot_ids: set[str]) -> None:
    if bundle.get("round_id") != "R2a":
        return
    stored = bundle.get("bracket_resolution")
    if not isinstance(stored, dict) or not isinstance(stored.get("bracket"), dict) or not isinstance(stored.get("resolution"), dict):
        raise ValueError("R2a: official bracket resolution is missing or malformed")
    identity = bundle["seed_identity"]
    bracket = build_opening_round_bracket(identity["seeded_bot_ids"])
    results = {}
    for row in bundle.get("bot_results", []):
        if not isinstance(row, dict) or row.get("bot_id") not in known_bot_ids:
            raise ValueError("R2a: malformed bot result for bracket verification")
        summary = row.get("summary", {})
        results[row["bot_id"]] = CompetitorResult(
            bot_id=row["bot_id"],
            seed=row.get("seed"),
            pnl_usd=row.get("round_pnl_usd"),
            qualified=row.get("qualified"),
            completed_round_trips=summary.get("completed_round_trips", 0),
        )
    expected = {
        "bracket": bracket,
        "resolution": resolve_opening_round(bracket, results),
    }
    if stored != expected:
        raise ValueError("R2a: stored bracket outcomes do not match the verified seeds and settled results")


def load_round_reports(reports_dir: str | Path) -> dict[str, dict[str, Any]]:
    root = Path(reports_dir)
    reports: dict[str, dict[str, Any]] = {}
    if not root.exists():
        return reports
    for round_id in KNOCKOUT_ROUNDS:
        path = root / f"{round_id}.json"
        if not path.exists():
            continue
        bundle = _read_json(path)
        if bundle.get("round_id") != round_id:
            raise ValueError(f"{path}: round_id does not match filename")
        if bundle.get("schema_version") != 1:
            raise ValueError(f"{path}: unsupported schema_version")
        result_ids = {row.get("bot_id") for row in bundle.get("bot_results", []) if isinstance(row, dict)}
        if len(result_ids) != 50:
            raise ValueError(f"{path}: malformed bot result roster")
        _verify_seed_identity(bundle, result_ids)
        _verify_r2a_bracket_resolution(bundle, result_ids)
        embedded_ledger = _verify_embedded_ledger(bundle, round_id)
        ledger_path = root / f"{round_id}-ledger.jsonl"
        if not ledger_path.is_file():
            raise ValueError(f"{path}: matching exported ledger file is missing")
        try:
            external_ledger = ledger_path.read_text(encoding="utf-8")
        except OSError as exc:
            raise ValueError(f"{ledger_path}: cannot read ledger: {exc}") from exc
        valid, message = RoundLedger.verify_jsonl(external_ledger)
        if not valid or external_ledger != embedded_ledger:
            raise ValueError(f"{ledger_path}: ledger file failed verification or differs from report: {message}")
        results = bundle.get("bot_results")
        if not isinstance(results, list) or len(results) != 50:
            raise ValueError(f"{path}: expected exactly 50 bot results")
        ids = [row.get("bot_id") for row in results]
        if any(not bot_id for bot_id in ids) or len(set(ids)) != 50:
            raise ValueError(f"{path}: bot IDs must be 50 unique non-empty values")
        trades = bundle.get("trades", [])
        if not isinstance(trades, list):
            raise ValueError(f"{path}: trades must be a list")
        if any(t.get("round_id") != round_id for t in trades):
            raise ValueError(f"{path}: trade belongs to a different round")
        _verify_trade_rows(bundle, round_id)
        reports[round_id] = bundle
    seen_gap = False
    for round_id in KNOCKOUT_ROUNDS:
        if round_id not in reports:
            seen_gap = True
        elif seen_gap:
            raise ValueError(f"{round_id}: cannot publish a later round before all earlier rounds")
    return reports


def merge_dashboard(latest: dict[str, Any],
                    reports: dict[str, dict[str, Any]]) -> dict[str, Any]:
    if latest.get("official_scope", latest.get("scope")) != list(OFFICIAL_SCOPE):
        raise ValueError("Dashboard official scope must be exactly R1g and R2a–R7b")
    bots = latest.get("bots")
    if not isinstance(bots, list) or len(bots) != 50:
        raise ValueError("Dashboard must contain exactly 50 named competitors")
    bot_by_id = {row.get("bot_id"): row for row in bots}
    if len(bot_by_id) != 50 or None in bot_by_id:
        raise ValueError("Dashboard bot IDs must be unique and non-empty")

    known = set(bot_by_id)
    seen_gap = False
    for official_round in KNOCKOUT_ROUNDS:
        if official_round not in reports:
            seen_gap = True
        elif seen_gap:
            raise ValueError(f"{official_round}: cannot publish a later round before all earlier rounds")

    for round_id, bundle in reports.items():
        if round_id not in KNOCKOUT_ROUNDS or bundle.get("round_id") != round_id:
            raise ValueError(f"{round_id}: report is outside official scope or has mismatched identity")
        if bundle.get("schema_version") != 1:
            raise ValueError(f"{round_id}: report schema is invalid")
        _verify_seed_identity(bundle, known)
        _verify_r2a_bracket_resolution(bundle, known)
        _verify_embedded_ledger(bundle, round_id)
        _verify_trade_rows(bundle, round_id)
        if len(bundle.get("bot_results", [])) != 50:
            raise ValueError(f"{round_id}: expected exactly 50 bot results")
        ids = {row["bot_id"] for row in bundle["bot_results"]}
        if ids != known:
            raise ValueError(f"{round_id}: report bot IDs do not match dashboard catalog")

    seen_gap = False
    for round_id in KNOCKOUT_ROUNDS:
        if round_id not in reports:
            seen_gap = True
        elif seen_gap:
            raise ValueError(f"{round_id}: cannot merge a later round before all earlier rounds")

    all_trades = []
    for round_id in KNOCKOUT_ROUNDS:
        if round_id in reports:
            all_trades.extend(reports[round_id].get("trades", []))
    all_trades.sort(key=lambda t: (t.get("timestamp_utc", ""), t.get("round_id", ""),
                                   t.get("bot_id", ""), t.get("trade_id", 0)))

    for bot_id, bot in bot_by_id.items():
        history = []
        for round_id in KNOCKOUT_ROUNDS:
            bundle = reports.get(round_id)
            if not bundle:
                continue
            result = next(row for row in bundle["bot_results"] if row["bot_id"] == bot_id)
            summary = result.get("summary", {})
            history.append({
                "round_id": round_id,
                "starting_balance": summary.get("starting_cash_usd", 100.0),
                "round_equity": summary.get("equity_usd", 100.0),
                "round_pnl": summary.get("round_pnl_usd", 0.0),
                "realized_pnl": summary.get("realized_pnl_usd", 0.0),
                "qualified": bool(result.get("qualified")),
                "qualification_reasons": result.get("qualification_reasons", []),
                "completed_round_trips": summary.get("completed_round_trips", 0),
                "dollar_minutes": summary.get("dollar_minutes", 0.0),
                "cumulative_buys": summary.get("cumulative_buys_usd", 0.0),
                "fees_paid": summary.get("fees_paid_usd", 0.0),
                "network_fees_paid": summary.get("network_fees_paid_usd", 0.0),
                "trades": summary.get("trade_count", 0),
            })
        bot["round_history"] = history
        bot["completed_rounds"] = len(history)
        bot["round_pnl_total"] = round(sum(r["round_pnl"] for r in history), 8)
        bot["net_pnl"] = bot["round_pnl_total"]
        bot["return_pct"] = (bot["round_pnl_total"] / (100.0 * len(history)) * 100.0) if history else 0.0
        bot["trades"] = sum(r["trades"] for r in history)
        if history:
            last = history[-1]
            bot["current_equity"] = last["round_equity"]
            bot["starting_balance"] = last["starting_balance"]
            bot["status"] = "QUALIFIED" if last["qualified"] else "FORFEIT"
        else:
            bot["current_equity"] = 100.0
            bot["starting_balance"] = 100.0
            bot["status"] = "WAITING"

    rounds_by_id = {row["id"]: row for row in latest["rounds"]}
    for round_id in KNOCKOUT_ROUNDS:
        round_row = rounds_by_id.get(round_id)
        if round_row is None:
            raise ValueError(f"Dashboard is missing official round {round_id}")
        if round_id in reports:
            bundle = reports[round_id]
            round_row["status"] = "COMPLETED"
            round_row["completed_at_utc"] = bundle.get("settled_at_utc")
            round_row["tick_count"] = bundle.get("tick_count", 0)
            round_row["ledger_integrity"] = bundle["ledger"]["integrity"]
            round_row["trades"] = len(bundle.get("trades", []))
        else:
            round_row["status"] = "PENDING"

    r2a_bundle = reports.get("R2a")
    r2a_bracket = r2a_bundle.get("bracket_resolution") if r2a_bundle else None
    if r2a_bracket is not None:
        if not isinstance(r2a_bracket, dict) or not isinstance(r2a_bracket.get("resolution"), dict):
            raise ValueError("R2a bracket resolution is malformed")
        resolution = r2a_bracket["resolution"]
        if resolution.get("round_id") != "R2a":
            raise ValueError("R2a bracket resolution has the wrong round identity")
        opening_row = rounds_by_id["R2a"]
        opening_row["matchups"] = [
            {
                "bot_a": row["bot_a"],
                "bot_b": row["bot_b"],
                "winner": row.get("winner_id"),
                "reason": row.get("reason"),
                "match_id": row.get("match_id"),
            }
            for row in resolution.get("match_outcomes", [])
        ]
        opening_row["bye_outcomes"] = resolution.get("bye_outcomes", [])
        opening_row["advancing_count"] = resolution.get("advancing_count", 0)
        opening_row["unresolved_matches"] = resolution.get("unresolved_matches", [])
    latest["bracket_resolution"] = r2a_bracket

    latest["official_scope"] = list(OFFICIAL_SCOPE)
    latest["scope"] = list(OFFICIAL_SCOPE)
    latest["trades"] = all_trades
    latest["round_reports"] = {
        round_id: {
            "settled_at_utc": reports[round_id].get("settled_at_utc"),
            "tick_count": reports[round_id].get("tick_count", 0),
            "trade_count": len(reports[round_id].get("trades", [])),
            "ledger_integrity": "PASS",
        }
        for round_id in KNOCKOUT_ROUNDS if round_id in reports
    }
    latest["last_updated_utc"] = max(
        (bundle.get("settled_at_utc", "") for bundle in reports.values()),
        default=latest.get("last_updated_utc"),
    )
    completed = len(reports)
    latest["status"] = "RESULTS_AVAILABLE" if completed else "NOT_STARTED"
    latest["status_note"] = (
        f"{completed} of 6 knockout rounds have verified reports. "
        "Each round uses an independent $100 account; cumulative P&L sums "
        "separate round results and does not compound bankroll."
        if completed else
        "No verified knockout reports are available. No tournament results are fabricated."
    )
    latest.setdefault("summary", {})["completed_rounds"] = completed
    latest["summary"]["completed_matches"] = sum(
        rounds_by_id[r]["matches"] or 0 for r in KNOCKOUT_ROUNDS if r in reports
    )
    latest["summary"]["active"] = 0
    latest["summary"]["qualified"] = sum(
        1 for bot in bots if bot.get("status") == "QUALIFIED"
    )
    latest["summary"]["eliminated"] = sum(
        1 for bot in bots if bot.get("status") == "FORFEIT"
    )
    return latest


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--latest", default="docs/arena50/data/latest.json")
    parser.add_argument("--reports-dir", default="data/arena50/rounds")
    args = parser.parse_args()
    latest_path = Path(args.latest)
    latest = _read_json(latest_path)
    reports = load_round_reports(args.reports_dir)
    merged = merge_dashboard(latest, reports)
    latest_path.write_text(json.dumps(merged, indent=2) + "\n", encoding="utf-8")
    print(f"Updated dashboard with {len(reports)} verified knockout round report(s).")


if __name__ == "__main__":
    main()

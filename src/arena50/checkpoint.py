"""Integrity-checked save/restore for an in-progress ARENA 50 paper round.

Checkpoints contain paper accounts and the complete hash-chained event ledger.
They never contain credentials, exchange sessions, or executable orders.
"""
from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime
from pathlib import Path
from typing import Any

from .catalog import BOT_CATALOG
from .config import Arena50Config, KNOCKOUT_ROUNDS
from .ledger import RoundLedger
from .paper import PaperAccount, PaperTrade, Position
from .round_runner import Arena50RoundSession

SCHEMA_VERSION = 1


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _aware(value: str | None, label: str) -> datetime | None:
    if value is None:
        return None
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError(f"{label} must include a timezone")
    return parsed


def _account_to_dict(account: PaperAccount) -> dict[str, Any]:
    return {
        "bot_id": account.bot_id,
        "round_id": account.round_id,
        "starting_cash": account.starting_cash,
        "cash": account.cash,
        "buy_fee_rate": account.buy_fee_rate,
        "sell_fee_rate": account.sell_fee_rate,
        "positions": {symbol: vars(position) for symbol, position in account.positions.items()},
        "trades": [vars(trade) for trade in account.trades],
        "cumulative_buys_usd": account.cumulative_buys_usd,
        "dollar_minutes": account.dollar_minutes,
        "completed_round_trips": account.completed_round_trips,
        "realized_pnl_usd": account.realized_pnl_usd,
        "fees_paid_usd": account.fees_paid_usd,
        "network_fees_paid_usd": account.network_fees_paid_usd,
        "last_mark_at": account._last_mark_at.isoformat() if account._last_mark_at else None,
        "last_prices": dict(account._last_prices),
    }


def _account_from_dict(data: dict[str, Any], round_id: str,
                       config: Arena50Config) -> PaperAccount:
    bot_id = data.get("bot_id")
    if bot_id not in {spec.bot_id for spec in BOT_CATALOG}:
        raise ValueError("Checkpoint contains an unknown competitor")
    if data.get("round_id") != round_id or data.get("starting_cash") != config.starting_cash:
        raise ValueError("Checkpoint account identity or starting bankroll is invalid")
    if (data.get("buy_fee_rate") != config.buy_fee_rate
            or data.get("sell_fee_rate") != config.sell_fee_rate):
        raise ValueError("Checkpoint account fee configuration is invalid")

    account = PaperAccount(
        bot_id=bot_id, round_id=round_id,
        starting_cash=config.starting_cash,
        buy_fee_rate=config.buy_fee_rate,
        sell_fee_rate=config.sell_fee_rate,
    )
    numeric_fields = (
        "cash", "cumulative_buys_usd", "dollar_minutes",
        "realized_pnl_usd", "fees_paid_usd", "network_fees_paid_usd",
    )
    for field in numeric_fields:
        value = float(data[field])
        if not __import__("math").isfinite(value):
            raise ValueError(f"Checkpoint account {field} is not finite")
        setattr(account, field, value)
    account.completed_round_trips = int(data["completed_round_trips"])
    if account.completed_round_trips < 0:
        raise ValueError("Checkpoint completed trade count cannot be negative")

    positions = data.get("positions")
    trades = data.get("trades")
    if not isinstance(positions, dict) or not isinstance(trades, list):
        raise ValueError("Checkpoint positions or trades are malformed")
    account.positions = {}
    for symbol, values in positions.items():
        if not isinstance(values, dict) or values.get("symbol") != symbol:
            raise ValueError("Checkpoint position identity mismatch")
        account.positions[symbol] = Position(**values)
    account.trades = [PaperTrade(**row) for row in trades]
    if [trade.trade_id for trade in account.trades] != list(range(1, len(account.trades) + 1)):
        raise ValueError("Checkpoint trade sequence is invalid")
    if account.completed_round_trips != sum(1 for t in account.trades if t.side == "SELL"):
        raise ValueError("Checkpoint completed round trips do not match sell ledger")
    if sum(1 for t in account.trades if t.side == "BUY") - account.completed_round_trips != len(account.positions):
        raise ValueError("Checkpoint open positions do not match trade history")
    account._last_mark_at = _aware(data.get("last_mark_at"), "last_mark_at")
    account._last_prices = {str(k): float(v) for k, v in data.get("last_prices", {}).items()}
    if any(not __import__("math").isfinite(v) or v <= 0 for v in account._last_prices.values()):
        raise ValueError("Checkpoint contains an invalid mark price")
    if set(account.positions) - set(account._last_prices):
        raise ValueError("Checkpoint is missing a mark price for an open position")
    if account.cash < -1e-8:
        raise ValueError("Checkpoint cash cannot be negative")
    return account


def save_checkpoint(session: Arena50RoundSession, path: str | Path) -> Path:
    """Atomically save a running round after a successfully processed tick."""
    if session.settled:
        raise ValueError("A settled round cannot be checkpointed as active")
    if session.last_tick is None or session.tick_count < 1:
        raise ValueError("Checkpoint requires at least one successfully processed tick")
    ledger_text = session.ledger.to_jsonl()
    valid, message = RoundLedger.verify_jsonl(ledger_text)
    if not valid:
        raise ValueError(f"Cannot checkpoint invalid ledger: {message}")
    payload = {
        "schema_version": SCHEMA_VERSION,
        "round_id": session.round_id,
        "seed_identity": session.seed_identity,
        "started_at": session.started.isoformat(),
        "last_tick": session.last_tick.isoformat(),
        "tick_count": session.tick_count,
        "accounts": {key: _account_to_dict(value) for key, value in session.accounts.items()},
        "ledger_events": session.ledger.events,
        "action_history": session.action_history,
    }
    envelope = {"payload": payload,
                "sha256": hashlib.sha256(_canonical(payload).encode("utf-8")).hexdigest()}
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(target.suffix + ".tmp")
    temporary.write_text(json.dumps(envelope, indent=2, sort_keys=True, allow_nan=False) + "\n",
                         encoding="utf-8")
    os.replace(temporary, target)
    return target


def load_checkpoint(path: str | Path,
                    config: Arena50Config | None = None) -> Arena50RoundSession:
    """Restore an active round only after validating envelope and ledger integrity."""
    cfg = config or Arena50Config()
    try:
        envelope = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Cannot read ARENA 50 checkpoint: {exc}") from exc
    if not isinstance(envelope, dict) or not isinstance(envelope.get("payload"), dict):
        raise ValueError("Checkpoint envelope is malformed")
    payload = envelope["payload"]
    digest = hashlib.sha256(_canonical(payload).encode("utf-8")).hexdigest()
    if envelope.get("sha256") != digest:
        raise ValueError("Checkpoint SHA-256 integrity check failed")
    if payload.get("schema_version") != SCHEMA_VERSION:
        raise ValueError("Unsupported checkpoint schema version")
    round_id = payload.get("round_id")
    if round_id not in KNOCKOUT_ROUNDS:
        raise ValueError("Checkpoint round is outside official knockout scope")
    started = payload.get("started_at")
    last_tick = _aware(payload.get("last_tick"), "last_tick")
    raw_accounts = payload.get("accounts")
    if not isinstance(raw_accounts, dict) or len(raw_accounts) != cfg.bot_count:
        raise ValueError("Checkpoint must contain exactly 50 paper accounts")
    accounts = {
        bot_id: _account_from_dict(row, round_id, cfg)
        for bot_id, row in raw_accounts.items()
    }
    expected = {spec.bot_id for spec in BOT_CATALOG}
    if set(accounts) != expected:
        raise ValueError("Checkpoint competitor roster does not match ARENA 50 catalog")
    seed_identity = payload.get("seed_identity")
    if seed_identity is not None:
        required_seed_fields = {"source_round", "source_artifact", "ranking_sha256", "source_file", "source_file_sha256", "seeded_bot_ids"}
        if not isinstance(seed_identity, dict) or set(seed_identity) != required_seed_fields:
            raise ValueError("Checkpoint R1g seed identity is malformed")
        for field in ("ranking_sha256", "source_file_sha256"):
            value = seed_identity.get(field)
            if not isinstance(value, str) or len(value) != 64 or any(ch not in "0123456789abcdef" for ch in value):
                raise ValueError("Checkpoint R1g seed fingerprint is invalid")
        if seed_identity.get("source_round") != "R1g" or not all(isinstance(seed_identity.get(k), str) and seed_identity[k].strip() for k in ("source_artifact", "source_file")):
            raise ValueError("Checkpoint R1g seed source identity is invalid")
        seeded_ids = seed_identity.get("seeded_bot_ids")
        if (not isinstance(seeded_ids, list) or len(seeded_ids) != 50
                or len(set(seeded_ids)) != 50
                or set(seeded_ids) != {spec.bot_id for spec in BOT_CATALOG}):
            raise ValueError("Checkpoint R1g seeded bot order is invalid")
        canonical = json.dumps(
            [{"rank": rank, "bot_id": bot_id} for rank, bot_id in enumerate(seeded_ids, 1)],
            sort_keys=True, separators=(",", ":"), ensure_ascii=False,
        )
        expected_ranking_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        if seed_identity.get("ranking_sha256") != expected_ranking_hash:
            raise ValueError("Checkpoint R1g ranking fingerprint does not match seeded bot order")
    session = Arena50RoundSession(round_id, started, accounts, cfg, seed_identity=seed_identity)
    if last_tick is None or last_tick < session.started or last_tick > session.ends:
        raise ValueError("Checkpoint last tick is outside its round")
    if session.started > last_tick:
        raise ValueError("Checkpoint timestamps are inconsistent")
    events = payload.get("ledger_events")
    if not isinstance(events, list) or not events:
        raise ValueError("Checkpoint ledger events are missing")
    ledger_text = "".join(_canonical(event) + "\n" for event in events)
    valid, message = RoundLedger.verify_jsonl(ledger_text)
    if not valid:
        raise ValueError(f"Checkpoint ledger integrity failed: {message}")
    if any(event.get("round_id") != round_id for event in events):
        raise ValueError("Checkpoint ledger contains a different round")
    tick_events = [event for event in events if event.get("event_type") == "MARKET_TICK"]
    tick_count = int(payload.get("tick_count", 0))
    if tick_count != len(tick_events) or tick_count < 1:
        raise ValueError("Checkpoint tick count does not match ledger")
    if _aware(tick_events[-1].get("timestamp"), "ledger tick timestamp") != last_tick:
        raise ValueError("Checkpoint last tick does not match the ledger")
    if any(event.get("event_type") not in {"MARKET_TICK", "PAPER_TRADE"}
           for event in events):
        raise ValueError("Checkpoint ledger contains an unsupported event type")
    # The hash chain proves the ledger is internally consistent, but the
    # checkpoint also carries account trade history. Require both records to
    # describe exactly the same fills before allowing a restart.
    ledger_trades = sorted(
        _canonical(event["payload"])
        for event in events if event.get("event_type") == "PAPER_TRADE"
    )
    account_trades = sorted(
        _canonical({"bot_id": bot_id, **vars(trade)})
        for bot_id, account in accounts.items()
        for trade in account.trades
    )
    if ledger_trades != account_trades:
        raise ValueError("Checkpoint account trades do not match the paper-trade ledger")
    session.ledger.events = events
    session.last_tick = last_tick
    session.tick_count = tick_count
    history = payload.get("action_history")
    if not isinstance(history, list) or len(history) != tick_count:
        raise ValueError("Checkpoint action history does not match tick count")
    session.action_history = history
    if any(_aware(row.get("timestamp"), "action timestamp") is None for row in history):
        raise ValueError("Checkpoint action history has invalid timestamps")
    if _aware(history[-1]["timestamp"], "action timestamp") != last_tick:
        raise ValueError("Checkpoint last action timestamp does not match last tick")
    for action, event in zip(history, tick_events):
        if action.get("timestamp") != event.get("timestamp"):
            raise ValueError("Checkpoint action history timestamp differs from ledger")
        if action.get("symbols") != event.get("payload", {}).get("symbols"):
            raise ValueError("Checkpoint action history symbols differ from ledger")
        if action.get("actions") != event.get("payload", {}).get("actions"):
            raise ValueError("Checkpoint action history decisions differ from ledger")
    return session

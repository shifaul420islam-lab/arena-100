"""Per-observation ARENA 50 paper position manager.

This consumes real, timestamped snapshots supplied by the caller. It handles
exits before new entries, never forces participation, and never calls an exchange.
"""
from __future__ import annotations

from datetime import datetime
from dataclasses import dataclass
from typing import Any

from arena100.strategies import evaluate_entry, should_exit
from .catalog import BOT_BY_ID, BOT_CATALOG
from .paper import PaperAccount
from .signals import size_entry


@dataclass(frozen=True)
class BotTickResult:
    bot_id: str
    symbol: str
    action: str
    reason: str
    trade_id: int | None = None


class Arena50PaperManager:
    def __init__(self, accounts: dict[str, PaperAccount]):
        expected = {b.bot_id for b in BOT_CATALOG}
        if set(accounts) != expected:
            raise ValueError("Manager requires exactly one account for every ARENA 50 bot")
        self.accounts = accounts

    def process_snapshot(self, symbol: str, market: Any, timestamp: str,
                         network_fee_usd: float = 0.0) -> list[BotTickResult]:
        if not symbol:
            raise ValueError("symbol is required")
        now = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
        results: list[BotTickResult] = []
        for spec in BOT_CATALOG:
            account = self.accounts[spec.bot_id]
            if symbol in account.positions:
                pos = account.positions[symbol]
                opened = datetime.fromisoformat(pos.opened_at.replace("Z", "+00:00"))
                held_minutes = max(0, int((now - opened).total_seconds() / 60))
                pnl_pct = (market.close / pos.entry_price - 1.0) * 100.0
                stop_pct = ((pos.entry_price - pos.stop_price) / pos.entry_price * 100.0
                            if pos.stop_price is not None else None)
                target_pct = ((pos.target_price - pos.entry_price) / pos.entry_price * 100.0
                              if pos.target_price is not None else None)
                account.mark({symbol: market.close}, timestamp)
                exit_now, reason = should_exit(
                    spec, market, pnl_pct, held_minutes,
                    stop_distance_pct=stop_pct,
                    target_distance_pct=target_pct,
                )
                if exit_now:
                    trade = account.sell(symbol, market.close, timestamp,
                                          network_fee_usd=network_fee_usd,
                                          reason=reason)
                    results.append(BotTickResult(spec.bot_id, symbol, "SELL",
                                                 reason, trade.trade_id))
                else:
                    results.append(BotTickResult(spec.bot_id, symbol, "HOLD",
                                                 "POSITION_OPEN", None))
                continue

            if account.positions:
                results.append(BotTickResult(spec.bot_id, symbol, "HOLD",
                                             "ANOTHER_POSITION_ALREADY_OPEN", None))
                continue
            signal = evaluate_entry(spec, market)
            if signal.action != "BUY":
                results.append(BotTickResult(spec.bot_id, symbol, "HOLD",
                                             signal.reason, None))
                continue
            gross, _ = size_entry(spec, signal, account.cash, account.cash,
                                  market.close, account.buy_fee_rate)
            if gross <= 0:
                results.append(BotTickResult(spec.bot_id, symbol, "HOLD",
                                             "RISK_SIZE_ZERO", None))
                continue
            decision = type("PaperEntryDecision", (), {
                "action": "BUY", "gross_buy_usd": gross,
                "symbol": symbol, "reference_price": market.close,
                "reason": signal.reason,
                "stop_price": market.close * (1 - signal.stop_distance_pct / 100),
                "target_price": market.close * (1 + signal.target_distance_pct / 100),
            })()
            trade = account.buy(
                symbol, decision.reference_price, decision.gross_buy_usd,
                timestamp, network_fee_usd=network_fee_usd,
                reason=decision.reason, stop_price=decision.stop_price,
                target_price=decision.target_price,
            )
            results.append(BotTickResult(spec.bot_id, symbol, "BUY",
                                         signal.reason, trade.trade_id))
        return results

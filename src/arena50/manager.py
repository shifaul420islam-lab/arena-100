"""Per-observation ARENA 50 paper position manager.

Consumes caller-supplied snapshots. When an executable quote is supplied,
entries use ask and exits use bid. No exchange orders are ever sent.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime
import math
from typing import Any

from arena100.quote_validation import ExecutableQuote
from arena100.strategies import evaluate_entry, should_exit
from .catalog import BOT_CATALOG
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

    def process_snapshot(
        self, symbol: str, market: Any, timestamp: str,
        network_fee_usd: float = 0.0, *,
        quote: ExecutableQuote | None = None,
        market_id: str | None = None,
        bot_ids: set[str] | None = None,
    ) -> list[BotTickResult]:
        if not symbol:
            raise ValueError("symbol is required")
        now = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
        bid_price = ask_price = market.close
        exit_market = market
        if quote is not None:
            if not market_id or quote.market_id != market_id:
                raise ValueError("Executable quote market_id must match the requested market")
            quote.require_fresh(int(now.timestamp()))
            if market.spread_pct is None or not math.isclose(
                quote.spread_pct, market.spread_pct, rel_tol=1e-6, abs_tol=1e-6
            ):
                raise ValueError("Quote spread does not match the strategy snapshot")
            bid_price, ask_price = quote.bid_price, quote.ask_price
            # Exit decisions and mark-to-market use the executable sell side.
            exit_market = replace(market, close=bid_price)

        results: list[BotTickResult] = []
        selected_ids = {b.bot_id for b in BOT_CATALOG} if bot_ids is None else set(bot_ids)
        known_ids = {b.bot_id for b in BOT_CATALOG}
        if not selected_ids or not selected_ids.issubset(known_ids):
            raise ValueError("bot_ids must contain known ARENA 50 bot IDs")
        for spec in BOT_CATALOG:
            if spec.bot_id not in selected_ids:
                continue
            account = self.accounts[spec.bot_id]
            if symbol in account.positions:
                pos = account.positions[symbol]
                opened = datetime.fromisoformat(pos.opened_at.replace("Z", "+00:00"))
                held_minutes = max(0, int((now - opened).total_seconds() / 60))
                pnl_pct = (bid_price / pos.entry_price - 1.0) * 100.0
                stop_pct = ((pos.entry_price - pos.stop_price) / pos.entry_price * 100.0
                            if pos.stop_price is not None else None)
                target_pct = ((pos.target_price - pos.entry_price) / pos.entry_price * 100.0
                              if pos.target_price is not None else None)
                account.mark({symbol: bid_price}, timestamp)
                exit_now, reason = should_exit(
                    spec, exit_market, pnl_pct, held_minutes,
                    stop_distance_pct=stop_pct,
                    target_distance_pct=target_pct,
                )
                if exit_now:
                    trade = account.sell(symbol, bid_price, timestamp,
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
                                  ask_price, account.buy_fee_rate)
            if gross <= 0:
                results.append(BotTickResult(spec.bot_id, symbol, "HOLD",
                                             "RISK_SIZE_ZERO", None))
                continue
            stop_price = ask_price * (1 - signal.stop_distance_pct / 100)
            target_price = ask_price * (1 + signal.target_distance_pct / 100)
            trade = account.buy(
                symbol, ask_price, gross, timestamp,
                network_fee_usd=network_fee_usd,
                reason=signal.reason, stop_price=stop_price,
                target_price=target_price,
            )
            results.append(BotTickResult(spec.bot_id, symbol, "BUY",
                                         signal.reason, trade.trade_id))
        return results

    def process_market_universe(
        self, bundles: list[Any], timestamp: str,
        network_fees_by_symbol: dict[str, float] | None = None,
    ) -> list[BotTickResult]:
        """Give every bot an independent choice across the supplied live markets.

        Existing positions are managed only against their own market. Bots with
        no open position evaluate every candidate and enter at most one market.
        Candidate order is deterministic; the first qualifying BUY is selected.
        """
        if not bundles:
            raise ValueError("At least one live market bundle is required")
        by_symbol = {item.symbol: item for item in bundles}
        if len(by_symbol) != len(bundles):
            raise ValueError("Market universe contains duplicate symbols")
        fees = network_fees_by_symbol or {}
        assignments: dict[str, set[str]] = {}
        for spec in BOT_CATALOG:
            account = self.accounts[spec.bot_id]
            if account.positions:
                held = next(iter(account.positions))
                if held not in by_symbol:
                    raise ValueError(
                        f"Live universe is missing open-position market {held} for {spec.bot_id}"
                    )
                assignments.setdefault(held, set()).add(spec.bot_id)
                continue
            chosen_symbol = bundles[0].symbol
            for item in bundles:
                if evaluate_entry(spec, item.snapshot).action == "BUY":
                    chosen_symbol = item.symbol
                    break
            assignments.setdefault(chosen_symbol, set()).add(spec.bot_id)

        results: list[BotTickResult] = []
        for symbol, bot_ids in assignments.items():
            item = by_symbol[symbol]
            results.extend(self.process_snapshot(
                item.symbol, item.snapshot, timestamp,
                network_fee_usd=fees.get(item.symbol, 0.0),
                quote=item.quote, market_id=item.quote_market_id,
                bot_ids=bot_ids,
            ))
        if len(results) != len(BOT_CATALOG):
            raise RuntimeError("Market-universe processing did not evaluate exactly 50 bots")
        if len({row.bot_id for row in results}) != len(BOT_CATALOG):
            raise RuntimeError("A bot received more than one market decision in this tick")
        return results

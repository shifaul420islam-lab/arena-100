"""Clock-controlled 60-minute ARENA 50 paper round coordinator.

The coordinator consumes caller-supplied live market bundles. It never fabricates
prices, forces a trade, sleeps, fetches network data, or sends exchange orders.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from typing import Any, Iterable

from .config import Arena50Config, OFFICIAL_SCOPE
from .ledger import RoundLedger
from .manager import Arena50PaperManager, BotTickResult
from .paper import PaperAccount
from .qualification import evaluate_participation


def _parse_aware(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("Round timestamps must include a timezone")
    return parsed


@dataclass(frozen=True)
class BotRoundResult:
    bot_id: str
    seed: int | None
    pnl_usd: float
    summary: dict[str, Any]
    qualified: bool
    qualification_reasons: tuple[str, ...]


@dataclass(frozen=True)
class RoundSettlement:
    round_id: str
    started_at: str
    settled_at: str
    bot_results: tuple[BotRoundResult, ...]


class Arena50RoundSession:
    def __init__(
        self,
        round_id: str,
        started_at: str,
        accounts: dict[str, PaperAccount],
        config: Arena50Config | None = None,
        seed_identity: dict[str, Any] | None = None,
    ):
        self.config = config or Arena50Config()
        if round_id not in OFFICIAL_SCOPE:
            raise ValueError("Round must be one of the official R1g or knockout stages")
        self.started = _parse_aware(started_at)
        self.ends = self.started + timedelta(minutes=self.config.round_minutes)
        self.round_id = round_id
        self.seed_identity = dict(seed_identity) if seed_identity is not None else None
        expected = {account.bot_id for account in accounts.values()}
        if len(accounts) != self.config.bot_count or len(expected) != self.config.bot_count:
            raise ValueError("Round session requires exactly 50 unique bot accounts")
        if any(account.round_id != round_id for account in accounts.values()):
            raise ValueError("Every account must belong to this round")
        self.accounts = accounts
        self.manager = Arena50PaperManager(accounts)
        self.ledger = RoundLedger(round_id)
        self.last_tick: datetime | None = None
        self.tick_count = 0
        self.action_history: list[dict[str, Any]] = []
        self.settled = False

    def process_tick(
        self,
        timestamp: str,
        bundles: Iterable[Any],
        network_fees_by_symbol: dict[str, Any] | None = None,
    ) -> list[BotTickResult]:
        if self.settled:
            raise ValueError("Round is already settled")
        now = _parse_aware(timestamp)
        if now < self.started or now > self.ends:
            raise ValueError("Tick timestamp is outside the 60-minute round")
        if self.last_tick is not None:
            elapsed = (now - self.last_tick).total_seconds()
            if elapsed < self.config.observation_seconds:
                raise ValueError("Market observations must be at least 20 seconds apart")
            if elapsed > self.config.observation_seconds * 2:
                raise ValueError("Missed the 20-second observation window; tick rejected")
        items = list(bundles)
        if not items:
            raise ValueError("At least one live market bundle is required per tick")
        symbols = [item.symbol for item in items]
        if len(symbols) != len(set(symbols)):
            raise ValueError("A market symbol may appear only once per tick")

        fees = network_fees_by_symbol or {}
        for item in items:
            item.quote.require_fresh(int(now.timestamp()))
            if item.quote_market_id != item.quote.market_id:
                raise ValueError("Bundle quote market identity is inconsistent")
        # Every bot independently evaluates every supplied market and receives
        # one decision per bot/market pair. The same bot may hold several coins.
        results = self.manager.process_market_universe(
            items, timestamp, network_fees_by_symbol=fees,
        )
        tick_event = {
            "symbols": symbols,
            "actions": [
                {"bot_id": r.bot_id, "symbol": r.symbol, "action": r.action,
                 "reason": r.reason, "trade_id": r.trade_id}
                for r in results
            ],
            # Record the fixed-size aggregate route quote separately from each
            # bot's actual order notional. It is a modeled reference, not an
            # exact-size fill quote or a quote from the DexScreener pool.
            "quote_observations": [
                {
                    "symbol": item.symbol,
                    "market_id": item.quote_market_id,
                    "provider": item.quote.provider,
                    "quote_notional_usd": item.quote.notional_usd,
                    "bid_price": item.quote.bid_price,
                    "ask_price": item.quote.ask_price,
                    "observed_at_seconds": item.quote.observed_at_seconds,
                    "price_basis": "AGGREGATED_ROUTE_REFERENCE",
                }
                for item in items
            ],
        }
        self.ledger.append("MARKET_TICK", timestamp, tick_event)
        for result in results:
            if result.trade_id is not None:
                account = self.accounts[result.bot_id]
                trade = account.trades[result.trade_id - 1]
                self.ledger.append(
                    "PAPER_TRADE", trade.timestamp,
                    {"bot_id": result.bot_id, **asdict(trade)},
                )
        self.last_tick = now
        self.tick_count += 1
        self.action_history.append({"timestamp": timestamp, **tick_event})
        return results

    def settle(
        self,
        timestamp: str,
        final_bundles: Iterable[Any],
        network_fees_by_symbol: dict[str, float] | None = None,
    ) -> RoundSettlement:
        if self.settled:
            raise ValueError("Round is already settled")
        now = _parse_aware(timestamp)
        if now < self.ends:
            raise ValueError("A 60-minute round cannot settle before its scheduled end")
        items = list(final_bundles)
        by_symbol = {item.symbol: item for item in items}
        if len(by_symbol) != len(items):
            raise ValueError("Final market bundles contain duplicate symbols")
        required = {symbol for account in self.accounts.values()
                    for symbol in account.positions}
        missing = required - set(by_symbol)
        if missing:
            raise ValueError(
                "Final executable bid quotes are missing for open positions: "
                + ", ".join(sorted(missing))
            )
        final_prices: dict[str, float] = {}
        for symbol in required:
            item = by_symbol[symbol]
            item.quote.require_fresh(int(now.timestamp()))
            if item.quote_market_id != item.quote.market_id:
                raise ValueError("Final bundle quote market identity is inconsistent")
            final_prices[symbol] = item.quote.bid_price

        fees = network_fees_by_symbol or {}
        if network_fees_by_symbol is not None:
            missing_fee_symbols = required - set(fees)
            if missing_fee_symbols:
                raise ValueError(
                    "Final network-fee estimates are missing for open positions: "
                    + ", ".join(sorted(missing_fee_symbols))
                )
        seed_by_bot_id: dict[str, int] = {}
        if self.seed_identity is not None:
            seeded_ids = self.seed_identity.get("seeded_bot_ids")
            if (not isinstance(seeded_ids, list) or len(seeded_ids) != self.config.bot_count
                    or len(set(seeded_ids)) != self.config.bot_count
                    or set(seeded_ids) != set(self.accounts)):
                raise ValueError("Round seed identity does not contain the exact 50-bot roster")
            seed_by_bot_id = {bot_id: rank for rank, bot_id in enumerate(seeded_ids, 1)}
        results: list[BotRoundResult] = []
        prior_trade_counts = {bot_id: len(account.trades)
                              for bot_id, account in self.accounts.items()}
        for bot_id, account in self.accounts.items():
            for symbol in list(account.positions):
                fee_entry = fees.get(symbol, 0.0)
                if isinstance(fee_entry, dict):
                    if "sell" not in fee_entry:
                        raise ValueError(f"SELL network fee is missing for {symbol}")
                    sell_network_fee = fee_entry["sell"]
                else:
                    sell_network_fee = fee_entry
                account.sell(
                    symbol, final_prices[symbol], timestamp,
                    network_fee_usd=sell_network_fee,
                    reason="ROUND_END",
                )
            summary = account.summary()
            participation = evaluate_participation(
                account.completed_round_trips,
                account.cumulative_buys_usd,
                account.dollar_minutes,
                self.config,
            )
            results.append(BotRoundResult(
                bot_id=bot_id,
                seed=seed_by_bot_id.get(bot_id),
                pnl_usd=float(summary["round_pnl_usd"]),
                summary=summary,
                qualified=participation.qualified,
                qualification_reasons=participation.reasons,
            ))

        for bot_id, account in self.accounts.items():
            for trade in account.trades[prior_trade_counts[bot_id]:]:
                self.ledger.append(
                    "PAPER_TRADE", trade.timestamp,
                    {"bot_id": bot_id, **asdict(trade)},
                )
        settlement = RoundSettlement(
            round_id=self.round_id,
            started_at=self.started.isoformat(),
            settled_at=now.isoformat(),
            bot_results=tuple(results),
        )
        self.ledger.append("ROUND_SETTLEMENT", timestamp, {
            "tick_count": self.tick_count,
            "bots": [
                {"bot_id": row.bot_id, "seed": row.seed, "pnl_usd": row.pnl_usd,
                 "summary": row.summary, "qualified": row.qualified,
                 "qualification_reasons": list(row.qualification_reasons)}
                for row in results
            ],
            "final_quote_observations": [
                {
                    "symbol": symbol,
                    "market_id": by_symbol[symbol].quote_market_id,
                    "provider": by_symbol[symbol].quote.provider,
                    "quote_notional_usd": by_symbol[symbol].quote.notional_usd,
                    "bid_price": by_symbol[symbol].quote.bid_price,
                    "ask_price": by_symbol[symbol].quote.ask_price,
                    "observed_at_seconds": by_symbol[symbol].quote.observed_at_seconds,
                    "price_basis": "AGGREGATED_ROUTE_REFERENCE",
                }
                for symbol in sorted(required)
            ],
        })
        self.settled = True
        return settlement

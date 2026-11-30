"""Deterministic paper execution engine for one-hour R1g simulations.

The engine consumes timestamped, completed-candle market snapshots. It never
fetches or fabricates prices; a live adapter must supply real observations.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from .config import TournamentConfig
from .models import RoundResult, Trade
from .qualification import evaluate_qualification
from .strategies import BOT_CATALOG, MarketSnapshot, evaluate_entry, should_exit


@dataclass(frozen=True)
class MarketTick:
    market_id: str
    timestamp_seconds: int
    snapshot: MarketSnapshot
    bid_price: float
    ask_price: float

    def __post_init__(self):
        import math

        if not self.market_id or self.timestamp_seconds <= 0:
            raise ValueError("Market identity and positive timestamp are required")
        if (not math.isfinite(self.bid_price) or not math.isfinite(self.ask_price)
                or self.bid_price <= 0 or self.ask_price <= 0
                or self.ask_price < self.bid_price):
            raise ValueError("A valid positive bid/ask quote is required")
        self.snapshot.validate()


@dataclass
class _Position:
    market_id: str
    quantity: float
    entry_price: float
    entry_timestamp: int
    stop_pct: float
    target_pct: float
    notional: float


def simulate_r1g(
    ticks: Iterable[MarketTick],
    config: TournamentConfig | None = None,
    network_fee_per_trade: float = 0.0,
    round_id: str = "R1g",
) -> list[RoundResult]:
    """Run all 100 bots against real supplied ticks for a single R1g window.

    Buy/sell fees are charged on notional. BUY fills use the observed ask;
    SELL fills and open-position marks use the observed bid. Stops/targets are
    evaluated using the completed candle's indicators and the executable bid,
    not a candle-close fill. The adapter must supply fresh bid/ask observations
    and timestamps within a single 60-minute window.
    """
    cfg = config or TournamentConfig()
    if round_id not in {"R1g", "PAPER-DRY-RUN"}:
        raise ValueError("Unsupported paper round identifier")
    if network_fee_per_trade < 0:
        raise ValueError("network fee cannot be negative")
    rows = sorted(list(ticks), key=lambda t: (t.timestamp_seconds, t.market_id))
    if not rows:
        raise ValueError("R1g requires at least one real market observation")
    start, end = rows[0].timestamp_seconds, rows[-1].timestamp_seconds
    if end - start > cfg.round_minutes * 60:
        raise ValueError("Market observations exceed the configured round duration")
    if len({(t.timestamp_seconds, t.market_id) for t in rows}) != len(rows):
        raise ValueError("Duplicate market observation timestamp")

    results = []
    for bot in BOT_CATALOG:
        cash = cfg.starting_cash
        position: _Position | None = None
        trades: list[Trade] = []
        cumulative_buys = 0.0
        dollar_minutes = 0.0
        network_fees = 0.0
        last_time = start
        last_price = None
        entry_count = 0

        for tick in rows:
            if position is not None:
                elapsed_minutes = max(0.0, (tick.timestamp_seconds - last_time) / 60.0)
                if last_price is not None:
                    marked = position.quantity * last_price
                    dollar_minutes += marked * elapsed_minutes
                if position.market_id == tick.market_id:
                    market = tick.snapshot
                    unrealized_pct = (tick.bid_price / position.entry_price - 1.0) * 100.0
                    held_minutes = int((tick.timestamp_seconds - position.entry_timestamp) / 60)
                    exit_now, reason = should_exit(
                        bot, market, unrealized_pct, held_minutes,
                        stop_distance_pct=position.stop_pct,
                        target_distance_pct=position.target_pct,
                    )
                    if exit_now:
                        gross = position.quantity * tick.bid_price
                        fee = gross * cfg.sell_fee_rate
                        cash += gross - fee - network_fee_per_trade
                        network_fees += network_fee_per_trade
                        trades.append(Trade("SELL", gross, tick.bid_price,
                                            tick.timestamp_seconds, network_fee_per_trade))
                        position = None

            last_time = tick.timestamp_seconds
            last_price = tick.bid_price if position and position.market_id == tick.market_id else last_price

            if position is None and entry_count < bot.max_trades_per_round and tick.timestamp_seconds < end:
                signal = evaluate_entry(bot, tick.snapshot)
                if signal.action == "BUY":
                    equity = cash
                    stop_fraction = signal.stop_distance_pct / 100.0
                    risk_cash = equity * signal.risk_budget_pct / 100.0
                    risk_limited_notional = risk_cash / stop_fraction if stop_fraction > 0 else 0.0
                    allocation_cap = equity * signal.max_position_pct / 100.0
                    affordable = max(0.0, cash - network_fee_per_trade) / (1.0 + cfg.buy_fee_rate)
                    notional = min(risk_limited_notional, allocation_cap, affordable)
                    if notional >= 1.0:
                        fee = notional * cfg.buy_fee_rate
                        cash -= notional + fee + network_fee_per_trade
                        if cash >= -1e-8:
                            quantity = notional / tick.ask_price
                            network_fees += network_fee_per_trade
                            trades.append(Trade("BUY", notional, tick.ask_price,
                                                tick.timestamp_seconds, network_fee_per_trade))
                            cumulative_buys += notional
                            position = _Position(tick.market_id, quantity,
                                                 tick.ask_price, tick.timestamp_seconds,
                                                 signal.stop_distance_pct,
                                                 signal.target_distance_pct, notional)
                            last_price = tick.bid_price
                            entry_count += 1
                        else:
                            cash += notional + fee + network_fee_per_trade
                            network_fees -= network_fee_per_trade

        if position is not None:
            matching = [t for t in rows if t.market_id == position.market_id]
            final_tick = matching[-1]
            gross = position.quantity * final_tick.bid_price
            fee = gross * cfg.sell_fee_rate
            cash += gross - fee - network_fee_per_trade
            network_fees += network_fee_per_trade
            trades.append(Trade("SELL", gross, final_tick.bid_price,
                                final_tick.timestamp_seconds, network_fee_per_trade))
            position = None

        equity = cash
        qualification = evaluate_qualification(cumulative_buys, dollar_minutes, cfg)
        results.append(RoundResult(
            bot_id=bot.bot_id, round_id=round_id, seed=None,
            starting_cash=cfg.starting_cash, ending_equity=equity,
            cumulative_buys=cumulative_buys, dollar_minutes=dollar_minutes,
            qualified=qualification.qualified, trades=trades,
            network_fees=network_fees,
        ))
    return results

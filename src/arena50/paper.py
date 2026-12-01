"""Deterministic spot-only paper ledger for one ARENA 50 bot in one round.

No exchange, wallet, key, network request, or real order execution is used.
Amounts passed to buy() are gross quote-currency spend before the buy fee.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from math import isfinite
from typing import Any

from .config import Arena50Config


class PaperTradingError(ValueError):
    pass


@dataclass
class Position:
    symbol: str
    quantity: float
    entry_price: float
    entry_gross_usd: float
    entry_fee_usd: float
    entry_network_fee_usd: float
    opened_at: str
    stop_price: float | None = None
    target_price: float | None = None


@dataclass(frozen=True)
class PaperTrade:
    trade_id: int
    side: str
    symbol: str
    timestamp: str
    price: float
    quantity: float
    gross_usd: float
    fee_usd: float
    network_fee_usd: float
    reason: str
    realized_pnl_usd: float | None = None


@dataclass
class PaperAccount:
    bot_id: str
    round_id: str
    starting_cash: float = 100.0
    cash: float = field(init=False)
    buy_fee_rate: float = 0.005
    sell_fee_rate: float = 0.005
    positions: dict[str, Position] = field(default_factory=dict)
    trades: list[PaperTrade] = field(default_factory=list)
    cumulative_buys_usd: float = 0.0
    dollar_minutes: float = 0.0
    completed_round_trips: int = 0
    realized_pnl_usd: float = 0.0
    fees_paid_usd: float = 0.0
    network_fees_paid_usd: float = 0.0
    _last_mark_at: datetime | None = field(default=None, repr=False)
    _last_prices: dict[str, float] = field(default_factory=dict, repr=False)

    def __post_init__(self) -> None:
        if not self.bot_id or not self.round_id:
            raise PaperTradingError("bot_id and round_id are required")
        if self.starting_cash != 100.0:
            raise PaperTradingError("Each bot starts each round with exactly $100")
        self.cash = float(self.starting_cash)

    @staticmethod
    def _validate_amount(value: float, label: str, allow_zero: bool = False) -> float:
        try:
            number = float(value)
        except (TypeError, ValueError) as exc:
            raise PaperTradingError(f"{label} must be numeric") from exc
        if not isfinite(number) or (number < 0 if allow_zero else number <= 0):
            raise PaperTradingError(f"{label} must be finite and {'non-negative' if allow_zero else 'positive'}")
        return number

    def _accrue_exposure(self, timestamp: str, prices: dict[str, float]) -> None:
        try:
            now = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
        except (TypeError, ValueError) as exc:
            raise PaperTradingError("timestamp must be ISO-8601") from exc
        if self._last_mark_at is not None:
            elapsed = (now - self._last_mark_at).total_seconds() / 60.0
            if elapsed < 0:
                raise PaperTradingError("timestamps must be chronological")
            for symbol, position in self.positions.items():
                # Integrate the last known mark over the elapsed interval; the
                # newly arrived quote applies only to the next interval.
                price = self._last_prices.get(symbol, prices.get(symbol))
                if price is not None:
                    self.dollar_minutes += position.quantity * price * elapsed
        self._last_mark_at = now
        self._last_prices.update(prices)

    def buy(self, symbol: str, price: float, gross_usd: float, timestamp: str,
            *, network_fee_usd: float = 0.0, reason: str = "STRATEGY_ENTRY",
            stop_price: float | None = None, target_price: float | None = None) -> PaperTrade:
        if not symbol or symbol in self.positions:
            raise PaperTradingError("symbol required; only one open position per symbol")
        price = self._validate_amount(price, "price")
        gross = self._validate_amount(gross_usd, "gross_usd")
        network_fee = self._validate_amount(network_fee_usd, "network_fee_usd", True)
        fee = gross * self.buy_fee_rate
        total = gross + fee + network_fee
        if total > self.cash + 1e-9:
            raise PaperTradingError("Insufficient paper cash for notional, buy fee and network fee")
        self._accrue_exposure(timestamp, {})
        qty = gross / price
        position = Position(symbol, qty, price, gross, fee, network_fee, timestamp,
                            stop_price, target_price)
        self.positions[symbol] = position
        self.cash -= total
        self.cumulative_buys_usd += gross
        self.fees_paid_usd += fee
        self.network_fees_paid_usd += network_fee
        trade = PaperTrade(len(self.trades) + 1, "BUY", symbol, timestamp, price,
                           qty, gross, fee, network_fee, reason)
        self.trades.append(trade)
        self._last_prices[symbol] = price
        return trade

    def mark(self, prices: dict[str, float], timestamp: str) -> None:
        clean = {s: self._validate_amount(p, f"price[{s}]") for s, p in prices.items()}
        self._accrue_exposure(timestamp, clean)

    def sell(self, symbol: str, price: float, timestamp: str,
             *, network_fee_usd: float = 0.0, reason: str = "STRATEGY_EXIT") -> PaperTrade:
        if symbol not in self.positions:
            raise PaperTradingError("cannot sell without an open position")
        price = self._validate_amount(price, "price")
        network_fee = self._validate_amount(network_fee_usd, "network_fee_usd", True)
        self._accrue_exposure(timestamp, {symbol: price})
        pos = self.positions.pop(symbol)
        gross = pos.quantity * price
        fee = gross * self.sell_fee_rate
        net_proceeds = gross - fee - network_fee
        allocated_cost = pos.entry_gross_usd + pos.entry_fee_usd + pos.entry_network_fee_usd
        pnl = net_proceeds - allocated_cost
        self.cash += net_proceeds
        self.realized_pnl_usd += pnl
        self.fees_paid_usd += fee
        self.network_fees_paid_usd += network_fee
        self.completed_round_trips += 1
        trade = PaperTrade(len(self.trades) + 1, "SELL", symbol, timestamp, price,
                           pos.quantity, gross, fee, network_fee, reason, pnl)
        self.trades.append(trade)
        return trade

    def close_all(self, prices: dict[str, float], timestamp: str,
                  reason: str = "ROUND_END") -> list[PaperTrade]:
        closed = []
        for symbol in list(self.positions):
            if symbol not in prices:
                raise PaperTradingError(f"missing final price for open position: {symbol}")
            closed.append(self.sell(symbol, prices[symbol], timestamp, reason=reason))
        return closed

    def equity(self, prices: dict[str, float]) -> float:
        value = self.cash
        for symbol, pos in self.positions.items():
            if symbol not in prices:
                raise PaperTradingError(f"missing mark price for open position: {symbol}")
            value += pos.quantity * self._validate_amount(prices[symbol], f"price[{symbol}]")
        return value

    def summary(self, prices: dict[str, float] | None = None) -> dict[str, Any]:
        prices = prices or {}
        equity = self.equity(prices) if self.positions else self.cash
        pnl = equity - self.starting_cash
        return {
            "bot_id": self.bot_id, "round_id": self.round_id,
            "starting_cash_usd": self.starting_cash, "cash_usd": round(self.cash, 8),
            "equity_usd": round(equity, 8), "round_pnl_usd": round(pnl, 8),
            "realized_pnl_usd": round(self.realized_pnl_usd, 8),
            "cumulative_buys_usd": round(self.cumulative_buys_usd, 8),
            "dollar_minutes": round(self.dollar_minutes, 8),
            "completed_round_trips": self.completed_round_trips,
            "fees_paid_usd": round(self.fees_paid_usd, 8),
            "network_fees_paid_usd": round(self.network_fees_paid_usd, 8),
            "open_positions": len(self.positions), "trade_count": len(self.trades),
        }


def new_round_accounts(bot_ids: list[str], round_id: str,
                       config: Arena50Config | None = None) -> dict[str, PaperAccount]:
    cfg = config or Arena50Config()
    if len(bot_ids) != cfg.bot_count or len(set(bot_ids)) != cfg.bot_count:
        raise PaperTradingError("Exactly 50 unique competitor IDs are required")
    return {
        bot_id: PaperAccount(bot_id, round_id, cfg.starting_cash,
                             cfg.buy_fee_rate, cfg.sell_fee_rate)
        for bot_id in bot_ids
    }

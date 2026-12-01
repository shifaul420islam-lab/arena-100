"""ARENA 50 signal adapter and risk-bounded paper order sizing.

Consumes fully calculated market snapshots. It does not invent indicator values,
force entries, fetch data, or execute exchange orders.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from arena100.strategies import MarketSnapshot, Signal, evaluate_entry
from .catalog import BOT_CATALOG, BotSpec
from .paper import PaperAccount, PaperTradingError


@dataclass(frozen=True)
class EntryDecision:
    bot_id: str
    action: str
    reason: str
    symbol: str
    reference_price: float
    stop_price: float | None
    target_price: float | None
    gross_buy_usd: float
    risk_budget_usd: float
    signal: Signal


def size_entry(spec: BotSpec, signal: Signal, equity_usd: float,
               available_cash_usd: float, price_usd: float,
               buy_fee_rate: float = 0.005) -> tuple[float, float]:
    """Return (gross quote spend, risk budget); zero means no valid order."""
    values = (equity_usd, available_cash_usd, price_usd, buy_fee_rate,
              signal.stop_distance_pct, signal.risk_budget_pct,
              signal.max_position_pct)
    if any(v is None for v in values) or any(float(v) < 0 for v in values):
        raise ValueError("Sizing inputs must be non-negative numbers")
    if price_usd <= 0 or equity_usd <= 0 or signal.stop_distance_pct <= 0:
        return 0.0, 0.0
    risk_budget = equity_usd * signal.risk_budget_pct / 100.0
    risk_limited = risk_budget / (signal.stop_distance_pct / 100.0)
    allocation_limited = equity_usd * signal.max_position_pct / 100.0
    cash_limited = available_cash_usd / (1.0 + buy_fee_rate)
    gross = min(risk_limited, allocation_limited, cash_limited)
    # Dust-sized orders are not useful and should not be counted as participation.
    if gross < 5.0:
        return 0.0, risk_budget
    return round(gross, 8), round(risk_budget, 8)


def evaluate_competitors(symbol: str, market: MarketSnapshot,
                         accounts: dict[str, PaperAccount],
                         bots: Iterable[BotSpec] = BOT_CATALOG) -> list[EntryDecision]:
    """Evaluate one common observed snapshot independently for all 50 bots."""
    if not symbol:
        raise ValueError("symbol is required")
    if len(accounts) != 50:
        raise ValueError("Exactly 50 independent paper accounts are required")
    market.validate()
    decisions = []
    for spec in bots:
        account = accounts.get(spec.bot_id)
        if account is None:
            raise ValueError(f"Missing paper account for {spec.bot_id}")
        signal = evaluate_entry(spec, market)
        price = float(market.close)
        if signal.action != "BUY":
            decisions.append(EntryDecision(spec.bot_id, "HOLD", signal.reason,
                                           symbol, price, None, None, 0.0, 0.0, signal))
            continue
        equity = account.cash
        if account.positions:
            # Existing positions are marked to the supplied common close.
            equity = account.equity({s: price for s in account.positions})
        gross, risk_budget = size_entry(
            spec, signal, equity, account.cash, price, account.buy_fee_rate)
        if gross <= 0:
            decisions.append(EntryDecision(spec.bot_id, "HOLD",
                                           "Risk sizing produced no executable paper order",
                                           symbol, price, None, None, 0.0,
                                           risk_budget, signal))
            continue
        stop = price * (1.0 - signal.stop_distance_pct / 100.0)
        target = price * (1.0 + signal.target_distance_pct / 100.0)
        decisions.append(EntryDecision(spec.bot_id, "BUY", signal.reason, symbol,
                                       price, stop, target, gross, risk_budget, signal))
    return decisions


def execute_paper_entry(decision: EntryDecision, account: PaperAccount,
                        timestamp: str, network_fee_usd: float = 0.0):
    """Record a strategy-approved simulated buy; no external execution."""
    if decision.action != "BUY" or decision.gross_buy_usd <= 0:
        raise PaperTradingError("Only a valid BUY decision can be recorded")
    return account.buy(
        decision.symbol, decision.reference_price, decision.gross_buy_usd,
        timestamp, network_fee_usd=network_fee_usd,
        reason=decision.reason, stop_price=decision.stop_price,
        target_price=decision.target_price,
    )

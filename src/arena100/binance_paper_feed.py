"""Read-only Binance Spot adapter into the deterministic paper engine.

This adapter only builds validated observations. It never submits orders or
starts a tournament round.
"""
from __future__ import annotations

from arena100.binance_market_data import BinanceSpotClient
from arena100.binance_snapshot import build_binance_snapshot
from arena100.round_engine import MarketTick


def build_binance_market_tick(
    client: BinanceSpotClient,
    symbol: str,
    now_seconds: int,
    requested_notional_usd: float = 100.0,
    max_quote_age_seconds: int = 10,
) -> MarketTick:
    """Build one paper-engine tick from a fresh Binance Spot book and candles."""
    result = build_binance_snapshot(
        client,
        symbol,
        now_seconds,
        requested_notional_usd=requested_notional_usd,
        max_quote_age_seconds=max_quote_age_seconds,
    )
    expected_symbol = symbol.upper().strip()
    if result.symbol != expected_symbol:
        raise ValueError("Binance snapshot returned a different symbol")
    # Namespace exchange markets so they cannot collide with DEX pool IDs.
    market_id = f"binance:spot:{result.symbol}"
    return MarketTick(
        market_id=market_id,
        timestamp_seconds=result.quote_received_at_seconds,
        snapshot=result.snapshot,
        bid_price=result.bid_price,
        ask_price=result.ask_price,
    )

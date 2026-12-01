"""ARENA 50 adapter for completed multi-timeframe candles and fresh quotes.

This layer only constructs strategy inputs. It does not fetch candles, create
quotes, simulate fills, or execute orders.
"""
from __future__ import annotations

from collections.abc import Sequence

from arena100.candles import Candle
from arena100.indicators import build_market_snapshot
from arena100.quote_validation import ExecutableQuote
from arena100.strategies import MarketSnapshot


_INTERVALS = {"15m": 15 * 60, "1h": 60 * 60, "4h": 4 * 60 * 60}


def _require_completed(label: str, candles: Sequence[Candle], now_seconds: int) -> None:
    if not candles:
        raise ValueError(f"No {label} candles supplied")
    interval = _INTERVALS[label]
    if candles[-1].timestamp + interval > now_seconds:
        raise ValueError(f"Latest {label} candle is not complete")
    if any(candles[i].timestamp >= candles[i + 1].timestamp
           for i in range(len(candles) - 1)):
        raise ValueError(f"{label} candles must be strictly chronological")


def build_arena50_snapshot(
    candles_15m: Sequence[Candle],
    candles_1h: Sequence[Candle],
    candles_4h: Sequence[Candle],
    quote: ExecutableQuote,
    now_seconds: int,
    market_id: str,
) -> MarketSnapshot:
    """Build validated indicators from completed candles and a fresh exact-market quote.

    The 15m history must contain at least 201 completed bars for EMA200.
    The quote is checked for market identity and freshness; its observed spread
    becomes the strategy spread filter. The candle close remains the signal
    reference price, not an executable fill price.
    """
    if now_seconds <= 0 or not market_id:
        raise ValueError("A positive timestamp and market_id are required")
    if quote.market_id != market_id:
        raise ValueError("Executable quote belongs to a different market")
    quote.require_fresh(now_seconds)
    _require_completed("15m", candles_15m, now_seconds)
    _require_completed("1h", candles_1h, now_seconds)
    _require_completed("4h", candles_4h, now_seconds)
    snapshot = build_market_snapshot(
        candles_15m, candles_1h, candles_4h, quote, now_seconds, market_id
    )
    snapshot.validate()
    return snapshot

"""Build strategy snapshots from live Binance Spot data (read-only)."""
from __future__ import annotations

from dataclasses import dataclass

from arena100.binance_market_data import BinanceSpotClient, BinanceCandle
from arena100.candles import Candle
from arena100.indicators import build_market_snapshot
from arena100.quote_validation import ExecutableQuote
from arena100.strategies import MarketSnapshot


@dataclass(frozen=True)
class BinanceSnapshotResult:
    symbol: str
    observed_at_seconds: int
    snapshot: MarketSnapshot
    candles_15m: int
    candles_1h: int
    candles_4h: int
    requested_notional_usd: float


def _to_strategy_candle(row: BinanceCandle) -> Candle:
    # Binance quote volume is denominated in the pair's quote asset (USDT/USDC).
    return Candle(
        timestamp=row.open_time_ms // 1000,
        open=row.open,
        high=row.high,
        low=row.low,
        close=row.close,
        volume_usd=row.quote_volume,
    )


def build_binance_snapshot(
    client: BinanceSpotClient,
    symbol: str,
    now_seconds: int,
    requested_notional_usd: float = 100.0,
    max_quote_age_seconds: int = 10,
) -> BinanceSnapshotResult:
    """Fetch complete 15m/1h/4h history and build one validated snapshot.

    The best bid and ask quantities must each cover the requested notional.
    This is a conservative top-of-book size check, not a full depth/slippage
    model. No orders are submitted and no paper round is started.
    """
    pair = symbol.upper().strip()
    if not pair or not pair.isalnum():
        raise ValueError("A valid Binance symbol is required")
    if requested_notional_usd <= 0:
        raise ValueError("Requested notional must be positive")

    ticker = client.book_ticker(pair)
    ticker.require_fresh(now_seconds, max_quote_age_seconds)
    if ticker.bid_price * ticker.bid_quantity < requested_notional_usd:
        raise ValueError("Best bid quantity does not cover requested notional")
    if ticker.ask_price * ticker.ask_quantity < requested_notional_usd:
        raise ValueError("Best ask quantity does not cover requested notional")

    # For Binance Spot, the pair symbol is the market identity. The quote
    # validation structure is reused with explicit Binance identity labels.
    quote_assets = ("FDUSD", "USDT", "USDC", "TUSD", "USDP", "BUSD", "DAI")
    quote = next((asset for asset in quote_assets if pair.endswith(asset)), "UNKNOWN")
    base = pair[:-len(quote)] if quote != "UNKNOWN" else pair
    executable_quote = ExecutableQuote(
        market_id=pair,
        chain_id="binance_spot",
        base_address=base,
        quote_address=quote,
        base_symbol=base,
        quote_symbol=quote,
        bid_price=ticker.bid_price,
        ask_price=ticker.ask_price,
        notional_usd=requested_notional_usd,
        observed_at_seconds=ticker.received_at_seconds,
        provider="binance_spot_book_ticker_top_of_book",
    )

    rows_15m = client.klines(pair, "15m", limit=250, now_ms=now_seconds * 1000)
    rows_1h = client.klines(pair, "1h", limit=250, now_ms=now_seconds * 1000)
    rows_4h = client.klines(pair, "4h", limit=250, now_ms=now_seconds * 1000)
    if len(rows_15m) < 201:
        raise ValueError(f"Need 201 completed 15m candles for EMA200; received {len(rows_15m)}")
    if len(rows_1h) < 2 or len(rows_4h) < 2:
        raise ValueError("Need at least two completed candles on both 1h and 4h")

    snapshot = build_market_snapshot(
        [_to_strategy_candle(row) for row in rows_15m],
        [_to_strategy_candle(row) for row in rows_1h],
        [_to_strategy_candle(row) for row in rows_4h],
        executable_quote,
        now_seconds,
        pair,
    )
    snapshot.validate()
    return BinanceSnapshotResult(
        symbol=pair,
        observed_at_seconds=now_seconds,
        snapshot=snapshot,
        candles_15m=len(rows_15m),
        candles_1h=len(rows_1h),
        candles_4h=len(rows_4h),
        requested_notional_usd=requested_notional_usd,
    )

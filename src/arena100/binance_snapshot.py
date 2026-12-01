"""Build strategy snapshots from live Binance Spot data (read-only)."""
from __future__ import annotations

from dataclasses import dataclass

from arena100.binance_market_data import BinanceSpotClient, BinanceCandle
from arena100.candles import Candle
from arena100.indicators import build_market_snapshot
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
    bid_price: float
    ask_price: float
    quote_received_at_seconds: int


@dataclass(frozen=True)
class _BinanceSnapshotQuote:
    """Quote interface needed by indicators; no fabricated DEX token addresses."""
    market_id: str
    bid_price: float
    ask_price: float
    observed_at_seconds: int

    @property
    def spread_pct(self) -> float:
        midpoint = (self.bid_price + self.ask_price) / 2.0
        return (self.ask_price - self.bid_price) / midpoint * 100.0

    def require_fresh(self, now_seconds: int, max_age_seconds: int = 30) -> float:
        age = now_seconds - self.observed_at_seconds
        if age < 0 or age > max_age_seconds:
            raise ValueError("Binance Spot quote is future-dated or stale")
        return self.spread_pct


def _to_strategy_candle(row: BinanceCandle) -> Candle:
    # Binance quote volume is denominated in the pair's quote asset (e.g. USDT).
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

    Cumulative bid and ask depth within 0.5% of the best quote must each cover
    the requested notional. This validates displayed liquidity but does not
    model depth-weighted fills or slippage. No orders are submitted.
    """
    pair = symbol.upper().strip()
    if not pair or not pair.isalnum():
        raise ValueError("A valid Binance symbol is required")
    if requested_notional_usd <= 0:
        raise ValueError("Requested notional must be positive")
    if now_seconds <= 0:
        raise ValueError("Current timestamp must be positive")

    server_ms = client.server_time_ms()
    ticker = client.book_ticker(pair)
    depth = client.order_book_depth(pair, limit=100)
    # Use the client's clock after both HTTP responses so fresh observations
    # are not rejected at a one-second boundary.
    client_clock = getattr(client, "clock", None)
    clock_value = client_clock() if callable(client_clock) else None
    observed_now = int(clock_value) if isinstance(clock_value, (int, float)) else max(
        now_seconds, ticker.received_at_seconds, depth.received_at_seconds
    )
    ticker.require_fresh(observed_now, max_quote_age_seconds)
    depth.require_fresh(observed_now, max_quote_age_seconds)
    if ticker.symbol != pair or depth.symbol != pair:
        raise ValueError("Binance returned market data for a different symbol")
    # Do not require one price level alone to cover the whole paper allocation.
    # Sum executable displayed notional across up to 100 levels, but only
    # within 0.5% of the observed best quote to reject distant thin liquidity.
    bid_depth_usd = depth.notional_within("bid", ticker.bid_price, 0.5)
    ask_depth_usd = depth.notional_within("ask", ticker.ask_price, 0.5)
    if bid_depth_usd < requested_notional_usd:
        raise ValueError("Cumulative bid depth within 0.5% does not cover requested notional")
    if ask_depth_usd < requested_notional_usd:
        raise ValueError("Cumulative ask depth within 0.5% does not cover requested notional")

    rows_15m = client.klines(pair, "15m", limit=250, now_ms=server_ms)
    rows_1h = client.klines(pair, "1h", limit=250, now_ms=server_ms)
    rows_4h = client.klines(pair, "4h", limit=250, now_ms=server_ms)
    if len(rows_15m) < 201:
        raise ValueError(f"Need 201 completed 15m candles for EMA200; received {len(rows_15m)}")
    if len(rows_1h) < 2 or len(rows_4h) < 2:
        raise ValueError("Need at least two completed candles on both 1h and 4h")

    executable_quote = _BinanceSnapshotQuote(
        market_id=pair,
        bid_price=ticker.bid_price,
        ask_price=ticker.ask_price,
        observed_at_seconds=ticker.received_at_seconds,
    )
    snapshot = build_market_snapshot(
        [_to_strategy_candle(row) for row in rows_15m],
        [_to_strategy_candle(row) for row in rows_1h],
        [_to_strategy_candle(row) for row in rows_4h],
        executable_quote,
        observed_now,
        pair,
    )
    snapshot.validate()
    return BinanceSnapshotResult(
        symbol=pair,
        observed_at_seconds=observed_now,
        snapshot=snapshot,
        candles_15m=len(rows_15m),
        candles_1h=len(rows_1h),
        candles_4h=len(rows_4h),
        requested_notional_usd=requested_notional_usd,
        bid_price=ticker.bid_price,
        ask_price=ticker.ask_price,
        quote_received_at_seconds=ticker.received_at_seconds,
    )

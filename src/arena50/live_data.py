"""End-to-end read-only live market data adapter for ARENA 50.

GeckoTerminal supplies completed OHLCV history; 1inch supplies an aggregated
USDC executable bid/ask quote. The two providers have different market scopes:
the quote is an aggregated token route, not proof of execution in one DexScreener
pool. No wallet or transaction functionality is present.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from arena100.candles import Candle, GeckoTerminalClient
from arena100.oneinch_quotes import OneInchQuoteProvider, quote_pair
from arena100.quote_validation import ExecutableQuote
from arena100.strategies import MarketSnapshot
from .snapshot import build_arena50_snapshot


@dataclass(frozen=True)
class LiveMarketBundle:
    symbol: str
    dex_pair_address: str
    quote_market_id: str
    candles_15m: tuple[Candle, ...]
    candles_1h: tuple[Candle, ...]
    candles_4h: tuple[Candle, ...]
    quote: ExecutableQuote
    snapshot: MarketSnapshot


class Arena50LiveMarketData:
    """Fetch real candle history and a fresh executable route quote for one pair."""

    def __init__(
        self,
        quote_provider: Any | None = None,
        candle_client: Any | None = None,
    ):
        self.quote_provider = quote_provider or OneInchQuoteProvider()
        self.candle_client = candle_client or GeckoTerminalClient()

    def fetch(
        self,
        pair: Any,
        now_seconds: int,
        quote_notional_usd: float = 100.0,
    ) -> LiveMarketBundle:
        if str(pair.quote_symbol).upper() != "USDC":
            raise ValueError("ARENA 50 live executable quote path currently requires USDC pairs")
        c15 = self.candle_client.fetch_pool_ohlcv(
            pair.chain_id, pair.pair_address, "minute", 15, 250, now_seconds
        )
        c1h = self.candle_client.fetch_pool_ohlcv(
            pair.chain_id, pair.pair_address, "hour", 1, 250, now_seconds
        )
        c4h = self.candle_client.fetch_pool_ohlcv(
            pair.chain_id, pair.pair_address, "hour", 4, 250, now_seconds
        )
        quote = quote_pair(
            self.quote_provider, pair, quote_notional_usd, now_seconds
        )
        snapshot = build_arena50_snapshot(
            c15, c1h, c4h, quote, now_seconds, quote.market_id
        )
        return LiveMarketBundle(
            symbol=f"{pair.base_symbol}/{pair.quote_symbol}",
            dex_pair_address=pair.pair_address,
            quote_market_id=quote.market_id,
            candles_15m=tuple(c15),
            candles_1h=tuple(c1h),
            candles_4h=tuple(c4h),
            quote=quote,
            snapshot=snapshot,
        )

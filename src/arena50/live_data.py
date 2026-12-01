"""End-to-end read-only live market data adapter for ARENA 50.

GeckoTerminal supplies completed OHLCV history; 1inch supplies an aggregated
USDC executable bid/ask quote. The quote is an aggregated token route, not
proof of execution in the specific DexScreener discovery pool.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
import time
from typing import Any, Callable

from arena100.candles import Candle, GeckoTerminalClient
from arena100.oneinch_quotes import OneInchQuoteProvider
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
        clock: Callable[[], float] = time.time,
    ):
        self.quote_provider = quote_provider or OneInchQuoteProvider()
        self.candle_client = candle_client or GeckoTerminalClient()
        self.clock = clock

    def fetch(
        self,
        pair: Any,
        now_seconds: int,
        quote_notional_usd: float = 100.0,
    ) -> LiveMarketBundle:
        if str(pair.quote_symbol).upper() != "USDC":
            raise ValueError("ARENA 50 live executable quote path currently requires USDC pairs")
        if quote_notional_usd <= 0 or not math.isfinite(quote_notional_usd):
            raise ValueError("Quote notional must be finite and positive")
        c15 = self.candle_client.fetch_pool_ohlcv(
            pair.chain_id, pair.pair_address, "minute", 15, 250, now_seconds
        )
        c1h = self.candle_client.fetch_pool_ohlcv(
            pair.chain_id, pair.pair_address, "hour", 1, 250, now_seconds
        )
        c4h = self.candle_client.fetch_pool_ohlcv(
            pair.chain_id, pair.pair_address, "hour", 4, 250, now_seconds
        )

        # Validate freshness after the network call, not before it. The 1inch
        # adapter timestamps the quote attempt; validating against a timestamp
        # captured before the request can incorrectly classify it as future-dated.
        market_id = (
            f"1inch-route:{pair.chain_id}:"
            f"{pair.base_address.lower()}:{pair.quote_address.lower()}"
        )
        quote = self.quote_provider.fetch_executable_quote(
            market_id, pair.chain_id, pair.base_address, pair.quote_address,
            pair.base_symbol, pair.quote_symbol, quote_notional_usd,
        )
        if not isinstance(quote, ExecutableQuote):
            raise ValueError("Quote provider returned an unsupported quote object")
        if (
            quote.market_id != market_id
            or quote.chain_id != pair.chain_id
            or quote.base_address.lower() != pair.base_address.lower()
            or quote.quote_address.lower() != pair.quote_address.lower()
            or quote.base_symbol.upper() != pair.base_symbol.upper()
            or quote.quote_symbol.upper() != pair.quote_symbol.upper()
        ):
            raise ValueError("Quote provider returned a different market or token pair")
        if not math.isclose(
            quote.notional_usd, quote_notional_usd, rel_tol=1e-9, abs_tol=1e-9
        ):
            raise ValueError("Quote size does not match the requested order notional")
        validation_now = max(now_seconds, int(self.clock()))
        quote.require_fresh(validation_now)

        snapshot = build_arena50_snapshot(
            c15, c1h, c4h, quote, validation_now, quote.market_id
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

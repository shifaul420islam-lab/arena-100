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

from arena100.candles import Candle
from arena100.oneinch_quotes import OneInchQuoteProvider
from arena100.quote_validation import ExecutableQuote
from arena100.strategies import MarketSnapshot
from .snapshot import build_arena50_snapshot
from .gecko import Arena50GeckoTerminalClient


@dataclass(frozen=True)
class LiveCandleSet:
    candles_15m: tuple[Candle, ...]
    candles_1h: tuple[Candle, ...]
    candles_4h: tuple[Candle, ...]
    candle_token: str
    fetched_at_seconds: int


@dataclass(frozen=True)
class LiveMarketBundle:
    symbol: str
    dex_pair_address: str
    quote_market_id: str
    candle_token: str
    candles_15m: tuple[Candle, ...]
    candles_1h: tuple[Candle, ...]
    candles_4h: tuple[Candle, ...]
    quote: ExecutableQuote
    snapshot: MarketSnapshot

class CandleQuoteMismatchError(ValueError):
    """Completed pool candles cannot be reconciled to the executable route."""


class Arena50LiveMarketData:
    """Fetch candles separately from 20-second executable quote refreshes."""

    def __init__(
        self,
        quote_provider: Any | None = None,
        candle_client: Any | None = None,
        clock: Callable[[], float] = time.time,
    ):
        self.quote_provider = quote_provider or OneInchQuoteProvider()
        self.candle_client = candle_client or Arena50GeckoTerminalClient()
        self.clock = clock

    @staticmethod
    def _market_id(pair: Any) -> str:
        return (
            f"1inch-route:{pair.chain_id}:"
            f"{pair.base_address.lower()}:{pair.quote_address.lower()}"
        )

    def fetch_candles(self, pair: Any, now_seconds: int) -> LiveCandleSet:
        if str(pair.quote_symbol).upper() != "USDC":
            raise ValueError("ARENA 50 live executable quote path currently requires USDC pairs")
        c15 = self.candle_client.fetch_pool_ohlcv(
            pair.chain_id, pair.pair_address, "minute", 15, 250, now_seconds,
            token="base",
        )
        c1h = self.candle_client.fetch_pool_ohlcv(
            pair.chain_id, pair.pair_address, "hour", 1, 250, now_seconds,
            token="base",
        )
        c4h = self.candle_client.fetch_pool_ohlcv(
            pair.chain_id, pair.pair_address, "hour", 4, 250, now_seconds,
            token="base",
        )
        return LiveCandleSet(tuple(c15), tuple(c1h), tuple(c4h), "base", now_seconds)

    def _quote(self, pair: Any, now_seconds: int,
               quote_notional_usd: float) -> tuple[ExecutableQuote, int]:
        if str(pair.quote_symbol).upper() != "USDC":
            raise ValueError("ARENA 50 live executable quote path currently requires USDC pairs")
        if quote_notional_usd <= 0 or not math.isfinite(quote_notional_usd):
            raise ValueError("Quote notional must be finite and positive")
        market_id = self._market_id(pair)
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
        return quote, validation_now

    def build_bundle(
        self, pair: Any, now_seconds: int, quote_notional_usd: float,
        candle_set: LiveCandleSet,
    ) -> LiveMarketBundle:
        quote, validation_now = self._quote(pair, now_seconds, quote_notional_usd)

        def price_gap(candles: tuple[Candle, ...]) -> float:
            if not candles:
                return float("inf")
            return abs(candles[-1].close - quote.mid_price) / quote.mid_price

        if candle_set.candle_token not in ("base", "quote"):
            raise ValueError("Cached candle token orientation is invalid")
        gap = price_gap(candle_set.candles_15m)
        if gap > 0.10:
            raise CandleQuoteMismatchError(
                "Cached GeckoTerminal candle price no longer matches the executable "
                f"quote within 10% (relative gap={gap:.4%}); refresh candle orientation"
            )
        snapshot = build_arena50_snapshot(
            candle_set.candles_15m, candle_set.candles_1h,
            candle_set.candles_4h, quote, validation_now, quote.market_id
        )
        return LiveMarketBundle(
            symbol=f"{pair.base_symbol}/{pair.quote_symbol}",
            dex_pair_address=pair.pair_address,
            quote_market_id=quote.market_id,
            candle_token=candle_set.candle_token,
            candles_15m=candle_set.candles_15m,
            candles_1h=candle_set.candles_1h,
            candles_4h=candle_set.candles_4h,
            quote=quote,
            snapshot=snapshot,
        )

    def quote(self, pair: Any, now_seconds: int,
              quote_notional_usd: float = 100.0) -> ExecutableQuote:
        """Validate a fresh route quote only; this deliberately makes no candle calls."""
        quote, _ = self._quote(pair, now_seconds, quote_notional_usd)
        return quote

    def fetch(
        self, pair: Any, now_seconds: int,
        quote_notional_usd: float = 100.0,
    ) -> LiveMarketBundle:
        if str(pair.quote_symbol).upper() != "USDC":
            raise ValueError("ARENA 50 live executable quote path currently requires USDC pairs")
        candle_set = self.fetch_candles(pair, now_seconds)
        quote, validation_now = self._quote(pair, now_seconds, quote_notional_usd)

        def price_gap(candles: tuple[Candle, ...] | list[Candle]) -> float:
            if not candles:
                return float("inf")
            return abs(candles[-1].close - quote.mid_price) / quote.mid_price

        if price_gap(candle_set.candles_15m) > 0.10:
            c15 = self.candle_client.fetch_pool_ohlcv(
                pair.chain_id, pair.pair_address, "minute", 15, 250, now_seconds,
                token="quote",
            )
            c1h = self.candle_client.fetch_pool_ohlcv(
                pair.chain_id, pair.pair_address, "hour", 1, 250, now_seconds,
                token="quote",
            )
            c4h = self.candle_client.fetch_pool_ohlcv(
                pair.chain_id, pair.pair_address, "hour", 4, 250, now_seconds,
                token="quote",
            )
            candle_set = LiveCandleSet(tuple(c15), tuple(c1h), tuple(c4h),
                                       "quote", now_seconds)
        if price_gap(candle_set.candles_15m) > 0.10:
            raise CandleQuoteMismatchError(
                "GeckoTerminal candle price does not match the executable quote "
                f"within 10% (relative gap={price_gap(candle_set.candles_15m):.4%})"
            )
        snapshot = build_arena50_snapshot(
            candle_set.candles_15m, candle_set.candles_1h,
            candle_set.candles_4h, quote, validation_now, quote.market_id
        )
        return LiveMarketBundle(
            symbol=f"{pair.base_symbol}/{pair.quote_symbol}",
            dex_pair_address=pair.pair_address,
            quote_market_id=quote.market_id,
            candle_token=candle_set.candle_token,
            candles_15m=candle_set.candles_15m,
            candles_1h=candle_set.candles_1h,
            candles_4h=candle_set.candles_4h,
            quote=quote,
            snapshot=snapshot,
        )


class Arena50CachedLiveMarketData:
    """Cache completed candle sets while obtaining a new two-sided quote each tick.

    GeckoTerminal candles refresh every 15 minutes, not every 20 seconds.
    If the cached 15m close diverges from the new route mid-price by over 10%,
    the adapter refreshes candle orientation immediately or fails closed.
    """

    def __init__(self, service: Arena50LiveMarketData,
                 candle_refresh_seconds: int = 900):
        if candle_refresh_seconds < 900:
            raise ValueError("Candle refresh cannot be more frequent than 15 minutes")
        self.service = service
        self.candle_refresh_seconds = candle_refresh_seconds
        self._cache: dict[tuple[str, str], LiveCandleSet] = {}

    def quote(self, pair: Any, now_seconds: int,
              quote_notional_usd: float = 100.0) -> ExecutableQuote:
        return self.service.quote(pair, now_seconds, quote_notional_usd)

    def fetch(self, pair: Any, now_seconds: int,
              quote_notional_usd: float = 100.0) -> LiveMarketBundle:
        key = (str(pair.chain_id), str(pair.pair_address).lower())
        cached = self._cache.get(key)
        due = (
            cached is None
            or now_seconds - cached.fetched_at_seconds >= self.candle_refresh_seconds
        )
        if due:
            cached = self.service.fetch_candles(pair, now_seconds)
        try:
            bundle = self.service.build_bundle(
                pair, now_seconds, quote_notional_usd, cached
            )
        except CandleQuoteMismatchError:
            # Resolve a genuine >10% candle/route divergence once; if the new
            # side still disagrees, build_bundle raises and the caller stops.
            c15 = self.service.candle_client.fetch_pool_ohlcv(
                pair.chain_id, pair.pair_address, "minute", 15, 250, now_seconds,
                token="quote" if cached.candle_token == "base" else "base",
            )
            c1h = self.service.candle_client.fetch_pool_ohlcv(
                pair.chain_id, pair.pair_address, "hour", 1, 250, now_seconds,
                token="quote" if cached.candle_token == "base" else "base",
            )
            c4h = self.service.candle_client.fetch_pool_ohlcv(
                pair.chain_id, pair.pair_address, "hour", 4, 250, now_seconds,
                token="quote" if cached.candle_token == "base" else "base",
            )
            cached = LiveCandleSet(tuple(c15), tuple(c1h), tuple(c4h),
                                   "quote" if cached.candle_token == "base" else "base",
                                   now_seconds)
            bundle = self.service.build_bundle(
                pair, now_seconds, quote_notional_usd, cached
            )
        self._cache[key] = cached
        return bundle

"""End-to-end read-only live market data adapter for ARENA 50.

GeckoTerminal supplies completed OHLCV history; 1inch supplies an aggregated
USDC executable bid/ask route for any discovered base token. The quote is an
aggregated route, not proof of execution in the DexScreener discovery pool.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
import time
from typing import Any, Callable

from arena100.candles import Candle
from arena100.quote_validation import ExecutableQuote
from arena100.strategies import MarketSnapshot
from .snapshot import build_arena50_snapshot
from .gecko import Arena50GeckoTerminalClient
from .oneinch import Arena50OneInchQuoteProvider
from .network_fee_provider import OneInchNetworkFeeProvider, NetworkFeeProviderError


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
        network_fee_provider: Any | None = None,
    ):
        self.quote_provider = quote_provider or Arena50OneInchQuoteProvider()
        self.candle_client = candle_client or Arena50GeckoTerminalClient()
        self.clock = clock
        if network_fee_provider is not None:
            self.network_fee_provider = network_fee_provider
        elif getattr(self.quote_provider, "api_key", None):
            self.network_fee_provider = OneInchNetworkFeeProvider(
                self.quote_provider.api_key,
                opener=self.quote_provider.opener,
                clock=self.clock,
                sleeper=self.quote_provider.sleeper,
                min_request_interval=self.quote_provider.min_request_interval,
                request_owner=self.quote_provider,
            )
        else:
            self.network_fee_provider = None

    def _route_quote_token(self, pair: Any) -> tuple[str, str]:
        resolver = getattr(self.quote_provider, "get_usdc_token", None)
        if callable(resolver):
            token = resolver(pair.chain_id)
            address = str(token.get("address", ""))
            symbol = str(token.get("symbol", "")).upper()
            if not address or symbol != "USDC":
                raise ValueError("1inch did not resolve a verified USDC route token")
            return address, symbol
        # Lightweight injected providers in unit tests may support only the
        # discovered stable-quoted market; production uses the resolver above.
        if str(pair.quote_symbol).upper() in Arena50OneInchQuoteProvider.SUPPORTED_STABLE_QUOTES:
            return str(pair.quote_address), str(pair.quote_symbol).upper()
        raise ValueError("Quote provider cannot resolve a USDC route for this market")

    @staticmethod
    def _market_id(pair: Any, quote_address: str) -> str:
        return (
            f"1inch-route:{pair.chain_id}:"
            f"{pair.base_address.lower()}:{quote_address.lower()}"
        )

    def fetch_candles(
        self, pair: Any, now_seconds: int,
        reference_price: float | None = None,
    ) -> LiveCandleSet:
        """Fetch 15m first, verify token orientation, then fetch 1h/4h once."""
        c15 = self.candle_client.fetch_pool_ohlcv(
            pair.chain_id, pair.pair_address, "minute", 15, 1000, now_seconds,
            token="base",
        )
        orientation = "base"
        if reference_price is not None:
            if not math.isfinite(reference_price) or reference_price <= 0:
                raise ValueError("Reference price must be finite and positive")
            base_gap = (
                abs(c15[-1].close - reference_price) / reference_price
                if c15 else float("inf")
            )
            if base_gap > 0.10:
                c15 = self.candle_client.fetch_pool_ohlcv(
                    pair.chain_id, pair.pair_address, "minute", 15, 1000,
                    now_seconds, token="quote",
                )
                orientation = "quote"
                quote_gap = (
                    abs(c15[-1].close - reference_price) / reference_price
                    if c15 else float("inf")
                )
                if quote_gap > 0.10:
                    raise CandleQuoteMismatchError(
                        "Neither GeckoTerminal 15m candle orientation matches "
                        f"the executable quote within 10% (gap={quote_gap:.4%})"
                    )

        c1h = self.candle_client.fetch_pool_ohlcv(
            pair.chain_id, pair.pair_address, "hour", 1, 250, now_seconds,
            token=orientation,
        )
        c4h = self.candle_client.fetch_pool_ohlcv(
            pair.chain_id, pair.pair_address, "hour", 4, 250, now_seconds,
            token=orientation,
        )
        return LiveCandleSet(
            tuple(c15), tuple(c1h), tuple(c4h), orientation, now_seconds
        )

    def _quote(self, pair: Any, now_seconds: int,
               quote_notional_usd: float) -> tuple[ExecutableQuote, int]:
        if quote_notional_usd <= 0 or not math.isfinite(quote_notional_usd):
            raise ValueError("Quote notional must be finite and positive")
        route_quote_address, route_quote_symbol = self._route_quote_token(pair)
        market_id = self._market_id(pair, route_quote_address)
        quote = self.quote_provider.fetch_executable_quote(
            market_id, pair.chain_id, pair.base_address, route_quote_address,
            pair.base_symbol, route_quote_symbol, quote_notional_usd,
        )
        if not isinstance(quote, ExecutableQuote):
            raise ValueError("Quote provider returned an unsupported quote object")
        if (
            quote.market_id != market_id
            or quote.chain_id != pair.chain_id
            or quote.base_address.lower() != pair.base_address.lower()
            or quote.quote_address.lower() != route_quote_address.lower()
            or quote.base_symbol.upper() != pair.base_symbol.upper()
            or quote.quote_symbol.upper() != route_quote_symbol.upper()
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
        quote: ExecutableQuote | None = None,
    ) -> LiveMarketBundle:
        if quote is None:
            quote, validation_now = self._quote(pair, now_seconds, quote_notional_usd)
        else:
            validation_now = max(now_seconds, int(self.clock()))
            quote.require_fresh(validation_now)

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
            # Symbol identity includes chain and token address so two assets
            # with the same ticker can never collide in paper positions/ledger.
            symbol=(
                f"{pair.base_symbol}/{quote.quote_symbol}"
                f"@{pair.chain_id}:{str(pair.base_address).lower()}"
            ),
            dex_pair_address=pair.pair_address,
            quote_market_id=quote.market_id,
            candle_token=candle_set.candle_token,
            candles_15m=candle_set.candles_15m,
            candles_1h=candle_set.candles_1h,
            candles_4h=candle_set.candles_4h,
            quote=quote,
            snapshot=snapshot,
        )

    def network_fees_for_bundles(self, bundles: list[LiveMarketBundle], now_seconds: int) -> dict[str, dict[str, float]]:
        """Return fresh, side-specific modeled gas fees for every active route."""
        if self.network_fee_provider is None:
            raise NetworkFeeProviderError("Network-fee provider is not configured")
        fees: dict[str, dict[str, float]] = {}
        inputs_by_chain: dict[tuple[str, str], Any] = {}
        for bundle in bundles:
            quote = bundle.quote
            resolver = getattr(self.quote_provider, "get_usdc_token", None)
            if not callable(resolver):
                raise NetworkFeeProviderError("Cannot resolve verified USDC for network-fee pricing")
            token = resolver(quote.chain_id)
            usdc_address = str(token.get("address", ""))
            if str(token.get("symbol", "")).upper() != "USDC" or not usdc_address:
                raise NetworkFeeProviderError("1inch did not resolve verified USDC for gas-price anchor")
            cache_key = (str(quote.chain_id), usdc_address.lower())
            inputs = inputs_by_chain.get(cache_key)
            if inputs is None:
                inputs = self.network_fee_provider.get_inputs(quote.chain_id, usdc_address)
                inputs_by_chain[cache_key] = inputs
            # Gas/spot lookups can take longer than the 30-second executable
            # quote lifetime. Fetch a new exact-market quote AFTER those calls;
            # never extend the old quote's timestamp or use stale route gas.
            fee_now_seconds = max(now_seconds, int(self.clock()))
            fresh_quote = self.quote_provider.fetch_executable_quote(
                quote.market_id, quote.chain_id, quote.base_address,
                quote.quote_address, quote.base_symbol, quote.quote_symbol,
                quote.notional_usd,
            )
            if not isinstance(fresh_quote, ExecutableQuote):
                raise ValueError("Network-fee pricing requires a refreshed executable quote")
            if (
                fresh_quote.market_id != quote.market_id
                or fresh_quote.chain_id != quote.chain_id
                or fresh_quote.base_address.lower() != quote.base_address.lower()
                or fresh_quote.quote_address.lower() != quote.quote_address.lower()
                or fresh_quote.notional_usd != quote.notional_usd
            ):
                raise ValueError("Refreshed network-fee quote does not match the original market")
            fresh_quote.require_fresh(fee_now_seconds)
            fees[bundle.symbol] = {
                "buy": float(self.network_fee_provider.fee_for_quote(
                    fresh_quote, "buy", inputs, fee_now_seconds
                )),
                "sell": float(self.network_fee_provider.fee_for_quote(
                    fresh_quote, "sell", inputs, fee_now_seconds
                )),
            }
        return fees

    def quote(self, pair: Any, now_seconds: int,
              quote_notional_usd: float = 100.0,
              route_options: dict[str, int] | None = None) -> ExecutableQuote:
        """Validate a fresh route quote only; this deliberately makes no candle calls."""
        if route_options is None:
            quote, _ = self._quote(pair, now_seconds, quote_notional_usd)
        else:
            route_quote_address, route_quote_symbol = self._route_quote_token(pair)
            market_id = self._market_id(pair, route_quote_address)
            quote = self.quote_provider.fetch_executable_quote(
                market_id, pair.chain_id, pair.base_address, route_quote_address,
                pair.base_symbol, route_quote_symbol, quote_notional_usd,
                route_options=route_options,
            )
            if not isinstance(quote, ExecutableQuote) or quote.market_id != market_id:
                raise ValueError("1inch route diagnostic returned an invalid market quote")
            validation_now = max(now_seconds, int(self.clock()))
            quote.require_fresh(validation_now)
        return quote

    def fetch(
        self, pair: Any, now_seconds: int,
        quote_notional_usd: float = 100.0,
    ) -> LiveMarketBundle:
        # The first quote is an orientation reference only. Candle requests
        # can take long enough to age it beyond the strict 30-second limit.
        orientation_quote, _ = self._quote(pair, now_seconds, quote_notional_usd)
        candle_set = self.fetch_candles(
            pair, now_seconds, orientation_quote.mid_price
        )
        # Re-quote after candle retrieval; never relax quote freshness.
        fresh_quote, _ = self._quote(
            pair, int(self.clock()), quote_notional_usd
        )
        return self.build_bundle(
            pair, int(self.clock()), quote_notional_usd,
            candle_set, quote=fresh_quote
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

    def network_fees_for_bundles(self, bundles: list[LiveMarketBundle], now_seconds: int) -> dict[str, dict[str, float]]:
        return self.service.network_fees_for_bundles(bundles, now_seconds)

    def quote(self, pair: Any, now_seconds: int,
              quote_notional_usd: float = 100.0,
              route_options: dict[str, int] | None = None) -> ExecutableQuote:
        return self.service.quote(pair, now_seconds, quote_notional_usd, route_options)

    def fetch(self, pair: Any, now_seconds: int,
              quote_notional_usd: float = 100.0) -> LiveMarketBundle:
        key = (str(pair.chain_id), str(pair.pair_address).lower())
        quote, _ = self.service._quote(pair, now_seconds, quote_notional_usd)
        cached = self._cache.get(key)
        due = (
            cached is None
            or now_seconds - cached.fetched_at_seconds >= self.candle_refresh_seconds
        )
        candles_refreshed = False
        if due:
            cached = self.service.fetch_candles(
                pair, now_seconds, reference_price=quote.mid_price
            )
            candles_refreshed = True
        else:
            def gap(candles: tuple[Candle, ...]) -> float:
                if not candles:
                    return float("inf")
                return abs(candles[-1].close - quote.mid_price) / quote.mid_price

            if gap(cached.candles_15m) > 0.10:
                # Test only the alternate 15m orientation first. Fetch 1h/4h
                # in that orientation only after the 15m price reconciles.
                alternate = "quote" if cached.candle_token == "base" else "base"
                c15 = self.service.candle_client.fetch_pool_ohlcv(
                    pair.chain_id, pair.pair_address, "minute", 15, 1000,
                    now_seconds, token=alternate,
                )
                alternate_gap = (
                    abs(c15[-1].close - quote.mid_price) / quote.mid_price
                    if c15 else float("inf")
                )
                if alternate_gap > 0.10:
                    raise CandleQuoteMismatchError(
                        "Neither cached nor alternate GeckoTerminal 15m candles "
                        "match the executable quote within 10% "
                        f"(alternate gap={alternate_gap:.4%})"
                    )
                c1h = self.service.candle_client.fetch_pool_ohlcv(
                    pair.chain_id, pair.pair_address, "hour", 1, 250,
                    now_seconds, token=alternate,
                )
                c4h = self.service.candle_client.fetch_pool_ohlcv(
                    pair.chain_id, pair.pair_address, "hour", 4, 250,
                    now_seconds, token=alternate,
                )
                cached = LiveCandleSet(
                    tuple(c15), tuple(c1h), tuple(c4h), alternate, now_seconds
                )
                candles_refreshed = True
        if candles_refreshed:
            # GeckoTerminal may take >30 seconds; refresh after those calls.
            quote, _ = self.service._quote(
                pair, int(self.service.clock()), quote_notional_usd
            )
        bundle = self.service.build_bundle(
            pair, int(self.service.clock()), quote_notional_usd,
            cached, quote=quote
        )

        self._cache[key] = cached
        return bundle

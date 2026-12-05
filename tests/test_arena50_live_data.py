import unittest
from types import SimpleNamespace

from arena100.candles import Candle
from arena100.quote_validation import ExecutableQuote
from arena50.live_data import (
    Arena50CachedLiveMarketData, Arena50LiveMarketData, CandleQuoteMismatchError,
)
from arena50.gecko import GeckoTerminalError


NOW = 2_000_000_000
BASE = "0x1111111111111111111111111111111111111111"
USDC = "0x2222222222222222222222222222222222222222"
ROUTE_ID = f"1inch-route:ethereum:{BASE}:{USDC}"


def candles(count, interval, scale=1.0):
    last = (NOW // interval) * interval - interval
    result = []
    previous = 100.0 * scale
    for i in range(count):
        timestamp = last - (count - 1 - i) * interval
        close = (100 + i * .025 + ((i % 7) - 3) * .012) * scale
        result.append(Candle(timestamp, previous, max(previous, close) * 1.002,
                             min(previous, close) * .998, close, 10000 + i * 10))
        previous = close
    return result


class FakeCandleClient:
    def __init__(self, inverted=False):
        self.calls = []
        self.inverted = inverted
    def fetch_pool_ohlcv(self, chain, pool, timeframe, aggregate, limit, now, token="base"):
        self.calls.append((chain, pool, timeframe, aggregate, limit, now, token))
        interval = 900 if timeframe == "minute" else aggregate * 3600
        count = 240 if timeframe == "minute" else 30
        scale = 0.01 if self.inverted and token == "base" else 1.0
        return candles(count, interval, scale)


class FakeQuoteProvider:
    def __init__(self, quote_time=NOW - 5, market_id=ROUTE_ID):
        self.quote_time = quote_time
        self.market_id = market_id
        self.calls = 0
    def fetch_executable_quote(self, market_id, chain_id, base_address,
                               quote_address, base_symbol, quote_symbol, notional):
        self.calls += 1
        return ExecutableQuote(
            market_id=self.market_id, chain_id=chain_id,
            base_address=base_address, quote_address=quote_address,
            base_symbol=base_symbol, quote_symbol=quote_symbol,
            bid_price=105.9, ask_price=106.0, notional_usd=notional,
            observed_at_seconds=self.quote_time, provider="test-aggregated-route",
        )


def pair(quote_symbol="USDC"):
    return SimpleNamespace(
        chain_id="ethereum", pair_address="0xpool",
        base_address=BASE, quote_address=USDC,
        base_symbol="TOKEN", quote_symbol=quote_symbol,
    )


class FakeUSDCResolverQuoteProvider(FakeQuoteProvider):
    def get_usdc_token(self, chain_id):
        return {"address": USDC, "symbol": "USDC", "decimals": 6}


class Arena50LiveDataTests(unittest.TestCase):
    def test_nonstable_pool_quote_uses_canonical_usdc_route(self):
        market = pair("WETH")
        market.quote_address = "0x3333333333333333333333333333333333333333"
        candle_client = FakeCandleClient()
        quote_provider = FakeUSDCResolverQuoteProvider()
        service = Arena50LiveMarketData(
            quote_provider, candle_client, clock=lambda: NOW
        )
        quote = service.quote(market, NOW, 40.0)
        self.assertEqual(quote.quote_symbol, "USDC")
        self.assertEqual(quote.quote_address.lower(), USDC.lower())
        self.assertEqual(quote.market_id, ROUTE_ID)

    def test_quote_only_probe_does_not_request_candles(self):
        candle_client = FakeCandleClient()
        quote_provider = FakeQuoteProvider()
        service = Arena50LiveMarketData(
            quote_provider, candle_client, clock=lambda: NOW
        )
        quote = service.quote(pair(), NOW, 40.0)
        self.assertEqual(quote.notional_usd, 40.0)
        self.assertEqual(quote_provider.calls, 1)
        self.assertEqual(candle_client.calls, [])

    def test_cached_quote_only_probe_does_not_populate_candle_cache(self):
        candle_client = FakeCandleClient()
        service = Arena50LiveMarketData(
            FakeQuoteProvider(), candle_client, clock=lambda: NOW
        )
        cached = Arena50CachedLiveMarketData(service)
        cached.quote(pair(), NOW, 40.0)
        self.assertEqual(service.quote_provider.calls, 1)
        self.assertEqual(candle_client.calls, [])
        self.assertEqual(cached._cache, {})

    def test_fetches_three_timeframes_and_builds_valid_aggregated_route_snapshot(self):
        candle_client = FakeCandleClient()
        service = Arena50LiveMarketData(
            FakeQuoteProvider(), candle_client, clock=lambda: NOW
        )
        bundle = service.fetch(pair(), NOW, 100.0)
        self.assertEqual(len(candle_client.calls), 3)
        self.assertTrue(all(call[-1] == "base" for call in candle_client.calls))
        self.assertEqual(
            [call[4] for call in candle_client.calls],
            [1000, 250, 250],
        )
        self.assertEqual(bundle.candle_token, "base")
        self.assertTrue(all(call[-1] == "base" for call in candle_client.calls))
        self.assertEqual(bundle.candle_token, "base")
        self.assertEqual(bundle.symbol, f"TOKEN/USDC@ethereum:{BASE.lower()}")
        self.assertEqual(bundle.quote_market_id, ROUTE_ID)
        self.assertEqual(len(bundle.candles_15m), 240)
        self.assertGreater(bundle.snapshot.close, 0)
        self.assertAlmostEqual(bundle.snapshot.spread_pct, bundle.quote.spread_pct)

    def test_fetch_refreshes_quote_after_slow_candle_requests(self):
        clock_state = {"now": NOW}

        class AdvancingCandleClient(FakeCandleClient):
            def fetch_pool_ohlcv(self, chain, pool, timeframe, aggregate, limit, now, token="base"):
                result = super().fetch_pool_ohlcv(
                    chain, pool, timeframe, aggregate, limit, now, token
                )
                clock_state["now"] += 15
                return result

        class CurrentTimeQuoteProvider(FakeQuoteProvider):
            def fetch_executable_quote(self, *args):
                self.calls += 1
                return ExecutableQuote(
                    market_id=ROUTE_ID, chain_id="ethereum",
                    base_address=BASE, quote_address=USDC,
                    base_symbol="TOKEN", quote_symbol="USDC",
                    bid_price=105.9, ask_price=106.0, notional_usd=args[-1],
                    observed_at_seconds=clock_state["now"],
                    provider="test-aggregated-route",
                )

        candle_client = AdvancingCandleClient()
        quote_provider = CurrentTimeQuoteProvider()
        service = Arena50LiveMarketData(
            quote_provider, candle_client, clock=lambda: clock_state["now"]
        )
        bundle = service.fetch(pair(), NOW, 40.0)
        self.assertEqual(quote_provider.calls, 2)
        self.assertEqual(bundle.quote.observed_at_seconds, clock_state["now"])

    def test_uses_quote_side_candles_when_pool_base_orientation_is_inverted(self):
        candle_client = FakeCandleClient(inverted=True)
        service = Arena50LiveMarketData(
            FakeQuoteProvider(), candle_client, clock=lambda: NOW
        )
        bundle = service.fetch(pair(), NOW, 100.0)
        self.assertEqual(bundle.candle_token, "quote")
        self.assertEqual(len(candle_client.calls), 4)
        self.assertEqual([call[-1] for call in candle_client.calls], ["base", "quote", "quote", "quote"])
        self.assertLess(abs(bundle.snapshot.close - bundle.quote.mid_price) / bundle.quote.mid_price, 0.10)

    def test_cached_adapter_refreshes_quotes_without_refetching_candles_each_tick(self):
        candle_client = FakeCandleClient()
        quote_provider = FakeQuoteProvider()
        service = Arena50LiveMarketData(
            quote_provider, candle_client, clock=lambda: NOW + 20
        )
        cached = Arena50CachedLiveMarketData(service)
        first = cached.fetch(pair(), NOW, 40.0)
        first_calls = len(candle_client.calls)
        second = cached.fetch(pair(), NOW + 20, 40.0)
        self.assertEqual(first_calls, 3)
        self.assertEqual(len(candle_client.calls), first_calls)
        self.assertEqual(quote_provider.calls, 3)
        self.assertEqual(first.quote.notional_usd, 40.0)
        self.assertEqual(second.quote.notional_usd, 40.0)
        self.assertEqual(second.candle_token, first.candle_token)

    def test_orientation_probe_checks_15m_before_requesting_1h_and_4h(self):
        candle_client = FakeCandleClient(inverted=True)
        service = Arena50LiveMarketData(
            FakeQuoteProvider(), candle_client, clock=lambda: NOW
        )
        bundle = service.fetch(pair(), NOW, 40.0)
        self.assertEqual(bundle.candle_token, "quote")
        self.assertEqual(
            [(call[2], call[-1]) for call in candle_client.calls],
            [
                ("minute", "base"),
                ("minute", "quote"),
                ("hour", "quote"),
                ("hour", "quote"),
            ],
        )

    def test_cached_adapter_resolves_inverted_pool_once_then_reuses_orientation(self):
        candle_client = FakeCandleClient(inverted=True)
        quote_provider = FakeQuoteProvider()
        service = Arena50LiveMarketData(
            quote_provider, candle_client, clock=lambda: NOW + 20
        )
        cached = Arena50CachedLiveMarketData(service)
        first = cached.fetch(pair(), NOW, 40.0)
        self.assertEqual(first.candle_token, "quote")
        self.assertEqual(len(candle_client.calls), 4)
        second = cached.fetch(pair(), NOW + 20, 40.0)
        self.assertEqual(second.candle_token, "quote")
        self.assertEqual(len(candle_client.calls), 4)
        self.assertEqual(quote_provider.calls, 3)

    def test_cached_adapter_fails_closed_if_both_candle_orientations_disagree(self):
        class AlwaysMismatchedClient(FakeCandleClient):
            def fetch_pool_ohlcv(self, chain, pool, timeframe, aggregate, limit, now, token="base"):
                self.calls.append((chain, pool, timeframe, aggregate, limit, now, token))
                interval = 900 if timeframe == "minute" else aggregate * 3600
                count = 240 if timeframe == "minute" else 30
                return candles(count, interval, 0.01)

        candle_client = AlwaysMismatchedClient()
        service = Arena50LiveMarketData(
            FakeQuoteProvider(), candle_client, clock=lambda: NOW + 20
        )
        cached = Arena50CachedLiveMarketData(service)
        with self.assertRaises(CandleQuoteMismatchError):
            cached.fetch(pair(), NOW, 40.0)
        self.assertEqual(len(candle_client.calls), 2)
        self.assertEqual(cached._cache, {})

    def test_cached_adapter_does_not_cache_when_orientation_refresh_is_rate_limited(self):
        class RateLimitedOnAlternateSide(FakeCandleClient):
            def fetch_pool_ohlcv(self, chain, pool, timeframe, aggregate, limit, now, token="base"):
                if token == "quote":
                    raise GeckoTerminalError("GeckoTerminal HTTP 429")
                return super().fetch_pool_ohlcv(
                    chain, pool, timeframe, aggregate, limit, now, token
                )

        candle_client = RateLimitedOnAlternateSide(inverted=True)
        service = Arena50LiveMarketData(
            FakeQuoteProvider(), candle_client, clock=lambda: NOW + 20
        )
        cached = Arena50CachedLiveMarketData(service)
        with self.assertRaisesRegex(GeckoTerminalError, "HTTP 429"):
            cached.fetch(pair(), NOW, 40.0)
        self.assertEqual(cached._cache, {})

    def test_injected_provider_without_usdc_resolver_rejects_unknown_quote(self):
        candle_client = FakeCandleClient()
        service = Arena50LiveMarketData(
            FakeQuoteProvider(), candle_client, clock=lambda: NOW
        )
        with self.assertRaisesRegex(ValueError, "cannot resolve a USDC route"):
            service.fetch(pair("EURC"), NOW, 100.0)
        self.assertEqual(candle_client.calls, [])

    def test_rejects_quote_timestamp_in_future_after_network_fetch(self):
        candle_client = FakeCandleClient()
        service = Arena50LiveMarketData(
            FakeQuoteProvider(quote_time=NOW + 1), candle_client, clock=lambda: NOW
        )
        with self.assertRaisesRegex(ValueError, "future"):
            service.fetch(pair(), NOW, 100.0)

    def test_rejects_aggregated_quote_for_wrong_token_route(self):
        candle_client = FakeCandleClient()
        service = Arena50LiveMarketData(
            FakeQuoteProvider(market_id="wrong-route"), candle_client, clock=lambda: NOW
        )
        with self.assertRaisesRegex(ValueError, "different market"):
            service.fetch(pair(), NOW, 100.0)


    def test_network_fee_map_uses_distinct_buy_and_sell_route_estimates(self):
        from decimal import Decimal

        class FakeFeeProvider:
            def __init__(self):
                self.input_calls = []
                self.fee_calls = []
            def get_inputs(self, chain, usdc_address):
                self.input_calls.append((chain, usdc_address))
                return SimpleNamespace(chain_id=1)
            def fee_for_quote(self, quote, side, inputs, now_seconds):
                self.fee_calls.append((quote.chain_id, side, now_seconds))
                return Decimal("0.12") if side == "buy" else Decimal("0.23")

        fee_provider = FakeFeeProvider()
        current = [NOW]
        def get_inputs(chain, usdc_address):
            fee_provider.input_calls.append((chain, usdc_address))
            current[0] += 40  # Gas/spot lookups outlive the original quote.
            return SimpleNamespace(chain_id=1)
        fee_provider.get_inputs = get_inputs

        class FreshAfterFeeLookupProvider(FakeUSDCResolverQuoteProvider):
            def fetch_executable_quote(self, *args, **kwargs):
                self.calls += 1
                return ExecutableQuote(
                    market_id=ROUTE_ID, chain_id="ethereum",
                    base_address=BASE, quote_address=USDC,
                    base_symbol="TOKEN", quote_symbol="USDC",
                    bid_price=105.9, ask_price=106.0, notional_usd=args[-1],
                    observed_at_seconds=current[0],
                    provider="test-aggregated-route",
                    route_diagnostics={
                        "ask": {"gas": "100000"}, "bid": {"gas": "120000"},
                    },
                )

        quote_provider = FreshAfterFeeLookupProvider()
        service = Arena50LiveMarketData(
            quote_provider, FakeCandleClient(),
            clock=lambda: current[0], network_fee_provider=fee_provider,
        )
        quote = ExecutableQuote(
            market_id=ROUTE_ID, chain_id="ethereum",
            base_address=BASE, quote_address=USDC,
            base_symbol="TOKEN", quote_symbol="USDC",
            bid_price=105.9, ask_price=106.0, notional_usd=100.0,
            observed_at_seconds=NOW - 5, provider="test-aggregated-route",
            route_diagnostics={
                "ask": {"gas": "100000"}, "bid": {"gas": "120000"},
            },
        )
        bundle = SimpleNamespace(symbol="TOKEN/USDC@ethereum", quote=quote)
        fees = service.network_fees_for_bundles([bundle], NOW)
        self.assertEqual(fees, {
            "TOKEN/USDC@ethereum": {"buy": 0.12, "sell": 0.23},
        })
        self.assertEqual(fee_provider.input_calls, [("ethereum", USDC)])
        self.assertEqual(
            fee_provider.fee_calls,
            [("ethereum", "buy", NOW + 40), ("ethereum", "sell", NOW + 40)],
        )


if __name__ == "__main__":
    unittest.main()

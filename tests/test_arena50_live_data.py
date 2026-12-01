import unittest
from types import SimpleNamespace

from arena100.candles import Candle
from arena100.quote_validation import ExecutableQuote
from arena50.live_data import Arena50LiveMarketData


NOW = 2_000_000_000
BASE = "0x1111111111111111111111111111111111111111"
USDC = "0x2222222222222222222222222222222222222222"
ROUTE_ID = f"1inch-route:ethereum:{BASE}:{USDC}"


def candles(count, interval):
    last = (NOW // interval) * interval - interval
    result = []
    previous = 100.0
    for i in range(count):
        timestamp = last - (count - 1 - i) * interval
        close = 100 + i * .025 + ((i % 7) - 3) * .012
        result.append(Candle(timestamp, previous, max(previous, close) * 1.002,
                             min(previous, close) * .998, close, 10000 + i * 10))
        previous = close
    return result


class FakeCandleClient:
    def __init__(self):
        self.calls = []
    def fetch_pool_ohlcv(self, chain, pool, timeframe, aggregate, limit, now):
        self.calls.append((chain, pool, timeframe, aggregate, limit, now))
        interval = 900 if timeframe == "minute" else aggregate * 3600
        count = 240 if timeframe == "minute" else 30
        return candles(count, interval)


class FakeQuoteProvider:
    def __init__(self, quote_time=NOW - 5, market_id=ROUTE_ID):
        self.quote_time = quote_time
        self.market_id = market_id
    def fetch_executable_quote(self, market_id, chain_id, base_address,
                               quote_address, base_symbol, quote_symbol, notional):
        return ExecutableQuote(
            market_id=self.market_id, chain_id=chain_id,
            base_address=base_address, quote_address=quote_address,
            base_symbol=base_symbol, quote_symbol=quote_symbol,
            bid_price=1.0, ask_price=1.0003, notional_usd=notional,
            observed_at_seconds=self.quote_time, provider="test-aggregated-route",
        )


def pair(quote_symbol="USDC"):
    return SimpleNamespace(
        chain_id="ethereum", pair_address="0xpool",
        base_address=BASE, quote_address=USDC,
        base_symbol="TOKEN", quote_symbol=quote_symbol,
    )


class Arena50LiveDataTests(unittest.TestCase):
    def test_fetches_three_timeframes_and_builds_valid_aggregated_route_snapshot(self):
        candle_client = FakeCandleClient()
        service = Arena50LiveMarketData(
            FakeQuoteProvider(), candle_client, clock=lambda: NOW
        )
        bundle = service.fetch(pair(), NOW, 100.0)
        self.assertEqual(len(candle_client.calls), 3)
        self.assertEqual(bundle.symbol, "TOKEN/USDC")
        self.assertEqual(bundle.quote_market_id, ROUTE_ID)
        self.assertEqual(len(bundle.candles_15m), 240)
        self.assertGreater(bundle.snapshot.close, 0)
        self.assertAlmostEqual(bundle.snapshot.spread_pct, bundle.quote.spread_pct)

    def test_rejects_non_usdc_pair_before_fetching(self):
        candle_client = FakeCandleClient()
        service = Arena50LiveMarketData(
            FakeQuoteProvider(), candle_client, clock=lambda: NOW
        )
        with self.assertRaisesRegex(ValueError, "USDC"):
            service.fetch(pair("USDT"), NOW, 100.0)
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


if __name__ == "__main__":
    unittest.main()

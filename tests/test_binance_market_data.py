import json
import unittest

from arena100.binance_market_data import (
    BinanceMarketDataError, BinanceSpotClient, BinanceBookTicker,
)


class FakeResponse:
    status = 200
    def __init__(self, payload):
        self.payload = json.dumps(payload).encode()
    def __enter__(self):
        return self
    def __exit__(self, *args):
        return False
    def read(self):
        return self.payload


class FakeOpener:
    def __init__(self, payloads):
        self.payloads = list(payloads)
        self.urls = []
    def __call__(self, request, timeout=10):
        self.urls.append(request.full_url)
        return FakeResponse(self.payloads.pop(0))


class BinanceMarketDataTests(unittest.TestCase):
    def test_spot_symbols_only_and_stable_quote_filter(self):
        opener = FakeOpener([{"symbols": [
            {"symbol": "BTCUSDT", "baseAsset": "BTC", "quoteAsset": "USDT",
             "status": "TRADING", "isSpotTradingAllowed": True},
            {"symbol": "BTCFDUSD", "baseAsset": "BTC", "quoteAsset": "FDUSD",
             "status": "TRADING", "isSpotTradingAllowed": True},
            {"symbol": "BTCUSDT", "baseAsset": "BTC", "quoteAsset": "USDT",
             "status": "BREAK", "isSpotTradingAllowed": True},
            {"symbol": "ABCUSDT", "baseAsset": "ABC", "quoteAsset": "USDT",
             "status": "TRADING", "isSpotTradingAllowed": False},
            {"symbol": "ETHBTC", "baseAsset": "ETH", "quoteAsset": "BTC",
             "status": "TRADING", "isSpotTradingAllowed": True},
        ]}])
        symbols = BinanceSpotClient(opener=opener).spot_symbols()
        self.assertEqual([s.symbol for s in symbols], ["BTCFDUSD", "BTCUSDT"])

    def test_book_ticker_validates_identity_and_spread(self):
        opener = FakeOpener([{"symbol": "BTCUSDT", "bidPrice": "100",
                              "bidQty": "2", "askPrice": "101", "askQty": "3",
                              "lastUpdateId": 42}])
        ticker = BinanceSpotClient(opener=opener, clock=lambda: 1000).book_ticker("btcusdt")
        self.assertEqual(ticker.symbol, "BTCUSDT")
        self.assertAlmostEqual(ticker.spread_pct, 100 * 1 / 100.5)
        ticker.require_fresh(1001)

    def test_rejects_mismatched_symbol(self):
        opener = FakeOpener([{"symbol": "ETHUSDT", "bidPrice": "100",
                              "bidQty": "2", "askPrice": "101", "askQty": "3"}])
        with self.assertRaises(BinanceMarketDataError):
            BinanceSpotClient(opener=opener).book_ticker("BTCUSDT")

    def test_rejects_stale_ticker(self):
        ticker = BinanceBookTicker("BTCUSDT", 100, 1, 101, 1, 100)
        with self.assertRaises(ValueError):
            ticker.require_fresh(111, max_age_seconds=10)

    def test_order_book_depth_parses_and_sums_multiple_levels(self):
        payload = {
            "lastUpdateId": 7,
            "bids": [["100", "0.5"], ["99.9", "1.0"]],
            "asks": [["100.1", "0.4"], ["100.2", "1.0"]],
        }
        client = BinanceSpotClient(opener=FakeOpener([payload]), clock=lambda: 1000)
        depth = client.order_book_depth("BTCUSDT", limit=100)
        self.assertEqual(depth.symbol, "BTCUSDT")
        self.assertAlmostEqual(depth.notional_within("ask", 100.1, 0.5), 140.24)
        self.assertAlmostEqual(depth.notional_within("bid", 100.0, 0.5), 149.9)

    def test_order_book_depth_rejects_malformed_levels(self):
        payload = {"bids": [["100", "1"]], "asks": [["101", "0"], ["102", "1"]]}
        client = BinanceSpotClient(opener=FakeOpener([payload]), clock=lambda: 1000)
        with self.assertRaises(BinanceMarketDataError):
            client.order_book_depth("BTCUSDT")

    def test_klines_exclude_forming_candle(self):
        rows = [
            [0, "10", "12", "9", "11", "100", 899, "1000", 10],
            [900, "11", "13", "10", "12", "110", 1799, "1200", 12],
            [1800, "12", "14", "11", "13", "120", 2699, "1300", 14],
        ]
        client = BinanceSpotClient(opener=FakeOpener([rows]), clock=lambda: 3)
        candles = client.klines("BTCUSDT", "15m", limit=3, now_ms=2000)
        self.assertEqual(len(candles), 2)
        self.assertEqual(candles[-1].close, 12)

    def test_rejects_unsupported_interval(self):
        with self.assertRaises(ValueError):
            BinanceSpotClient(opener=FakeOpener([])).klines("BTCUSDT", "7m")


if __name__ == "__main__":
    unittest.main()

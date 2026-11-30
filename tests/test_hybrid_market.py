import unittest
from unittest.mock import Mock

from arena100.binance_market_data import BinanceBookTicker, BinanceSymbol
from arena100.hybrid_market import HybridMarketUniverse
from arena100.market_data import DiscoveryResult


class HybridMarketTests(unittest.TestCase):
    def test_keeps_binance_and_dex_universes_separate(self):
        binance = Mock()
        binance.spot_symbols.return_value = [
            BinanceSymbol("BTCUSDT", "BTC", "USDT", "TRADING")
        ]
        dex_result = DiscoveryResult(
            observed_at="2026-11-30T00:00:00+00:00",
            raw_pair_count=2, eligible_pair_count=1,
            chain_ids=["ethereum"], observations=[], rejected={}, requests=2,
        )
        dex = Mock()
        dex.collect.return_value = dex_result
        snapshot = HybridMarketUniverse(binance, dex).collect()
        self.assertEqual(snapshot.binance_symbol_count, 1)
        self.assertEqual(snapshot.dex_pair_count, 1)
        self.assertEqual(snapshot.binance_provider, "binance_spot_public_market_data")
        self.assertEqual(snapshot.dex_provider, "dexscreener_discovery_only")
        self.assertEqual(snapshot.binance_spot_symbols[0].symbol, "BTCUSDT")

    def test_binance_book_must_be_fresh(self):
        binance = Mock()
        binance.book_ticker.return_value = BinanceBookTicker(
            "BTCUSDT", 100, 1, 101, 1, 100
        )
        universe = HybridMarketUniverse(binance, Mock())
        with self.assertRaises(ValueError):
            universe.fetch_binance_book("BTCUSDT", now_seconds=111, max_age_seconds=10)


if __name__ == "__main__":
    unittest.main()

import unittest
from unittest.mock import Mock

from arena100.binance_market_data import BinanceBookTicker, BinanceCandle
from arena100.binance_snapshot import build_binance_snapshot


def make_rows(count, interval_ms):
    rows = []
    for i in range(count):
        close = 100.0 + i * 0.01
        rows.append(BinanceCandle(
            open_time_ms=(i + 1) * interval_ms,
            open=close - 0.02,
            high=close + 0.05,
            low=close - 0.05,
            close=close,
            volume=100.0,
            close_time_ms=(i + 1) * interval_ms - 1,
            quote_volume=10000.0,
            trades=100,
        ))
    return rows


class BinanceSnapshotTests(unittest.TestCase):
    def test_builds_snapshot_from_completed_multi_timeframe_data(self):
        client = Mock()
        client.book_ticker.return_value = BinanceBookTicker(
            "BTCUSDT", 100.0, 10.0, 100.01, 10.0, 1000
        )
        client.klines.side_effect = [
            make_rows(220, 15 * 60 * 1000),
            make_rows(20, 60 * 60 * 1000),
            make_rows(20, 4 * 60 * 60 * 1000),
        ]
        result = build_binance_snapshot(client, "BTCUSDT", 1000, 100.0)
        self.assertEqual(result.symbol, "BTCUSDT")
        self.assertEqual(result.candles_15m, 220)
        self.assertGreater(result.snapshot.close, 0)
        self.assertGreaterEqual(result.snapshot.spread_pct, 0)
        self.assertEqual(client.klines.call_count, 3)

    def test_fails_closed_when_ema200_history_is_short(self):
        client = Mock()
        client.book_ticker.return_value = BinanceBookTicker(
            "BTCUSDT", 100.0, 10.0, 100.01, 10.0, 1000
        )
        client.klines.side_effect = [
            make_rows(200, 15 * 60 * 1000),
            make_rows(20, 60 * 60 * 1000),
            make_rows(20, 4 * 60 * 60 * 1000),
        ]
        with self.assertRaisesRegex(ValueError, "201 completed 15m"):
            build_binance_snapshot(client, "BTCUSDT", 1000, 100.0)

    def test_fails_when_top_of_book_cannot_cover_notional(self):
        client = Mock()
        client.book_ticker.return_value = BinanceBookTicker(
            "BTCUSDT", 100.0, 0.1, 100.01, 0.1, 1000
        )
        with self.assertRaisesRegex(ValueError, "does not cover"):
            build_binance_snapshot(client, "BTCUSDT", 1000, 100.0)


if __name__ == "__main__":
    unittest.main()

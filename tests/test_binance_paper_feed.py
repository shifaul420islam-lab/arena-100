import unittest
from types import SimpleNamespace
from unittest.mock import patch

from arena100.binance_paper_feed import build_binance_market_tick
from arena100.strategies import MarketSnapshot


def snapshot():
    return MarketSnapshot(
        close=100.0, ema_fast=99.0, ema_slow=98.0, ema_long=95.0,
        rsi=55.0, volume_ratio=1.2, adx=20.0, atr_pct=0.5,
        macd_hist=0.1, breakout_pct=0.2, vwap_gap_pct=0.1,
        momentum_15m=0.2, momentum_1h=0.3, momentum_4h=0.4,
        bb_percent_b=0.6, range_position=0.7, trend_strength=20.0,
        spread_pct=0.1,
    )


class BinancePaperFeedTests(unittest.TestCase):
    def test_builds_namespaced_tick_with_observed_bid_ask_and_timestamp(self):
        result = SimpleNamespace(
            symbol="BTCUSDT",
            snapshot=snapshot(),
            quote_received_at_seconds=1_800_000_000,
            bid_price=99.9,
            ask_price=100.1,
        )
        with patch("arena100.binance_paper_feed.build_binance_snapshot", return_value=result):
            tick = build_binance_market_tick(object(), "BTCUSDT", 1_800_000_001)
        self.assertEqual(tick.market_id, "binance:spot:BTCUSDT")
        self.assertEqual(tick.timestamp_seconds, 1_800_000_000)
        self.assertEqual(tick.bid_price, 99.9)
        self.assertEqual(tick.ask_price, 100.1)
        self.assertIs(tick.snapshot, result.snapshot)

    def test_does_not_relabel_a_different_exchange_symbol(self):
        result = SimpleNamespace(
            symbol="ETHUSDT",
            snapshot=snapshot(),
            quote_received_at_seconds=1_800_000_000,
            bid_price=99.9,
            ask_price=100.1,
        )
        with patch("arena100.binance_paper_feed.build_binance_snapshot", return_value=result):
            with self.assertRaisesRegex(ValueError, "different symbol"):
                build_binance_market_tick(object(), "BTCUSDT", 1_800_000_001)


if __name__ == "__main__":
    unittest.main()

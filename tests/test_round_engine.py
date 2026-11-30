import unittest
from unittest.mock import patch

from arena100.round_engine import MarketTick, simulate_r1g
from arena100.strategies import MarketSnapshot, Signal


def snapshot(price=100.0):
    return MarketSnapshot(
        close=price, ema_fast=98, ema_slow=99, ema_long=100,
        rsi=85, volume_ratio=0.1, adx=5, atr_pct=0.1,
        macd_hist=-0.2, breakout_pct=-1.0, vwap_gap_pct=-1.0,
        momentum_15m=-0.3, momentum_1h=-0.2, momentum_4h=-0.1,
        bb_percent_b=0.9, range_position=0.1, trend_strength=5,
        spread_pct=0.05,
    )


class RoundEngineTests(unittest.TestCase):
    def test_requires_real_observations(self):
        with self.assertRaises(ValueError):
            simulate_r1g([])

    def test_returns_one_fresh_bankroll_per_bot(self):
        ticks = [
            MarketTick("eth:pool-a", 1_700_000_000, snapshot(), 100.0, 100.0),
            MarketTick("eth:pool-a", 1_700_000_060, snapshot(101), 101.0, 101.0),
        ]
        results = simulate_r1g(ticks)
        self.assertEqual(len(results), 100)
        self.assertEqual({r.round_id for r in results}, {"R1g"})
        self.assertEqual({r.starting_cash for r in results}, {1000.0})
        self.assertTrue(all(r.ending_equity == 1000.0 for r in results))
        self.assertTrue(all(not r.qualified for r in results))

    def test_paper_fills_charge_both_side_fees(self):
        ticks = [
            MarketTick("eth:pool-a", 1_700_000_000, snapshot(), 100.0, 100.0),
            MarketTick("eth:pool-a", 1_700_000_060, snapshot(), 100.0, 100.0),
        ]
        buy_signal = Signal("BOT-001", "BUY", "test", 1.0, 2.0, 0.2, 8.0, 30)
        with patch("arena100.round_engine.evaluate_entry", return_value=buy_signal), \
             patch("arena100.round_engine.should_exit", return_value=(False, "HOLD")):
            results = simulate_r1g(ticks)
        first = results[0]
        self.assertEqual([trade.side for trade in first.trades], ["BUY", "SELL"])
        self.assertAlmostEqual(first.cumulative_buys, 80.0, places=6)
        self.assertAlmostEqual(first.ending_equity, 999.2, places=6)
        self.assertAlmostEqual(first.dollar_minutes, 80.0, places=6)

    def test_rejects_observations_outside_one_hour(self):
        ticks = [
            MarketTick("eth:pool-a", 1_700_000_000, snapshot(), 100.0, 100.0),
            MarketTick("eth:pool-a", 1_700_003_601, snapshot(), 100.0, 100.0),
        ]
        with self.assertRaises(ValueError):
            simulate_r1g(ticks)

    def test_buy_uses_ask_and_sell_uses_bid(self):
        ticks = [
            MarketTick("eth:pool-a", 1_700_000_000, snapshot(), 99.0, 101.0),
            MarketTick("eth:pool-a", 1_700_000_060, snapshot(), 99.0, 101.0),
        ]
        buy_signal = Signal("BOT-001", "BUY", "test", 1.0, 2.0, 0.2, 8.0, 30)
        with patch("arena100.round_engine.evaluate_entry", return_value=buy_signal), patch("arena100.round_engine.should_exit", return_value=(False, "HOLD")):
            first = simulate_r1g(ticks)[0]
        self.assertEqual([trade.side for trade in first.trades], ["BUY", "SELL"])
        self.assertEqual(first.trades[0].price, 101.0)
        self.assertEqual(first.trades[1].price, 99.0)
        expected_quantity = 80.0 / 101.0
        expected_equity = 1000.0 - 80.0 - 0.4 + expected_quantity * 99.0 * 0.995
        self.assertAlmostEqual(first.ending_equity, expected_equity, places=6)

    def test_entry_stop_remains_fixed_when_later_atr_expands(self):
        buy_tick = MarketTick(
            "binance:spot:BTCUSDT", 1_700_000_000, snapshot(),
            100.0, 101.0,
        )
        later_market = snapshot(99.0)
        later_market = MarketSnapshot(**{
            **later_market.__dict__, "atr_pct": 10.0,
        })
        loss_tick = MarketTick(
            "binance:spot:BTCUSDT", 1_700_000_060, later_market,
            98.9, 99.0,
        )
        buy_signal = Signal("BOT-001", "BUY", "test", 1.0, 2.0, 0.2, 8.0, 30)
        with patch("arena100.round_engine.evaluate_entry", return_value=buy_signal), \\
             patch("arena100.round_engine.should_exit", wraps=__import__(
                 "arena100.strategies", fromlist=["should_exit"]
             ).should_exit):
            result = simulate_r1g([buy_tick, loss_tick])[0]
        self.assertEqual([trade.side for trade in result.trades], ["BUY", "SELL"])
        self.assertEqual(result.trades[-1].timestamp_seconds, loss_tick.timestamp_seconds)

    def test_rejects_invalid_bid_ask(self):
        with self.assertRaises(ValueError):
            MarketTick("eth:pool-a", 1_700_000_000, snapshot(), 101.0, 100.0)
        with self.assertRaises(ValueError):
            MarketTick("eth:pool-a", 1_700_000_000, snapshot(), 0.0, 100.0)

    def test_rejects_duplicate_market_timestamps(self):
        tick = MarketTick("eth:pool-a", 1_700_000_000, snapshot(), 100.0, 100.0)
        with self.assertRaises(ValueError):
            simulate_r1g([tick, tick])


if __name__ == "__main__":
    unittest.main()

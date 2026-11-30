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
            MarketTick("eth:pool-a", 1_700_000_000, snapshot()),
            MarketTick("eth:pool-a", 1_700_000_060, snapshot(101)),
        ]
        results = simulate_r1g(ticks)
        self.assertEqual(len(results), 100)
        self.assertEqual({r.round_id for r in results}, {"R1g"})
        self.assertEqual({r.starting_cash for r in results}, {1000.0})
        self.assertTrue(all(r.ending_equity == 1000.0 for r in results))
        self.assertTrue(all(not r.qualified for r in results))

    def test_paper_fills_charge_both_side_fees(self):
        ticks = [
            MarketTick("eth:pool-a", 1_700_000_000, snapshot()),
            MarketTick("eth:pool-a", 1_700_000_060, snapshot()),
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
            MarketTick("eth:pool-a", 1_700_000_000, snapshot()),
            MarketTick("eth:pool-a", 1_700_003_601, snapshot()),
        ]
        with self.assertRaises(ValueError):
            simulate_r1g(ticks)

    def test_rejects_duplicate_market_timestamps(self):
        tick = MarketTick("eth:pool-a", 1_700_000_000, snapshot())
        with self.assertRaises(ValueError):
            simulate_r1g([tick, tick])


if __name__ == "__main__":
    unittest.main()

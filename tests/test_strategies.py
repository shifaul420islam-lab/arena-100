import unittest
from arena100.strategies import (
    BOT_CATALOG, FAMILIES, MarketSnapshot, evaluate_entry, get_bot,
    should_exit, validate_catalog,
)

class StrategyCatalogTests(unittest.TestCase):
    def setUp(self):
        self.market = MarketSnapshot(
            close=105, ema_fast=104, ema_slow=102, ema_long=100,
            rsi=55, volume_ratio=2.5, adx=28, atr_pct=1.0,
            macd_hist=0.08, breakout_pct=0.9, vwap_gap_pct=0.3,
            momentum_15m=0.8, momentum_1h=1.2, momentum_4h=2.0,
            bb_percent_b=0.8, range_position=0.9, trend_strength=30,
            spread_pct=0.05,
        )

    def test_exactly_100_unique_bots(self):
        self.assertEqual(len(BOT_CATALOG), 100)
        self.assertEqual(len({b.bot_id for b in BOT_CATALOG}), 100)

    def test_ten_families_and_ten_each(self):
        self.assertEqual(len(FAMILIES), 10)
        for family in FAMILIES:
            self.assertEqual(sum(b.family == family for b in BOT_CATALOG), 10)

    def test_all_parameter_sets_are_distinct(self):
        validate_catalog()
        self.assertEqual(len({tuple(sorted(b.parameters.items())) for b in BOT_CATALOG}), 100)

    def test_each_bot_has_own_risk_and_horizon(self):
        self.assertEqual(len({(b.risk_per_trade_pct, b.max_position_pct, b.max_hold_minutes)
                              for b in BOT_CATALOG}), 100)

    def test_unknown_bot_rejected(self):
        with self.assertRaises(ValueError):
            get_bot("BOT-999")

    def test_entry_returns_valid_action(self):
        for bot in BOT_CATALOG:
            signal = evaluate_entry(bot, self.market)
            self.assertIn(signal.action, ("BUY", "HOLD"))
            self.assertGreater(signal.stop_distance_pct, 0)
            self.assertGreater(signal.target_distance_pct, signal.stop_distance_pct)

    def test_missing_spread_is_rejected(self):
        values = dict(self.market.__dict__)
        values["spread_pct"] = None
        market = MarketSnapshot(**values)
        with self.assertRaises(ValueError):
            evaluate_entry("BOT-001", market)

    def test_spread_filter_blocks_entry(self):
        m = MarketSnapshot(**{**self.market.__dict__, "spread_pct": 99})
        self.assertEqual(evaluate_entry("BOT-001", m).action, "HOLD")

    def test_exit_risk_and_time_controls(self):
        self.assertEqual(should_exit("BOT-001", self.market, -99, 1)[1], "STOP_LOSS")
        self.assertEqual(should_exit("BOT-001", self.market, 0, 10000)[1], "MAX_HOLD_TIME")

    def test_catalog_risk_ceiling(self):
        self.assertTrue(all(b.risk_per_trade_pct <= 1 for b in BOT_CATALOG))
        self.assertTrue(all(b.max_position_pct <= 40 for b in BOT_CATALOG))

if __name__ == "__main__":
    unittest.main()

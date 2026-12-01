import unittest

from arena50.catalog import BOT_CATALOG, BOT_NAMES, validate_catalog
from arena50.config import Arena50Config, OFFICIAL_SCOPE, knockout_readiness
from arena50.qualification import evaluate_participation
from arena50.scoring import CompetitorResult, decide_match

class Arena50FoundationTests(unittest.TestCase):
    def test_exactly_50_named_unique_strategy_profiles(self):
        validate_catalog()
        self.assertEqual(len(BOT_CATALOG), 50)
        self.assertEqual(len(BOT_NAMES), 50)
        self.assertEqual(len({b.name for b in BOT_CATALOG}), 50)
        self.assertEqual(len({b.family for b in BOT_CATALOG}), 10)

    def test_official_config(self):
        cfg = Arena50Config()
        self.assertEqual(cfg.starting_cash, 100)
        self.assertEqual(cfg.round_minutes, 60)
        self.assertEqual(cfg.observation_seconds, 20)
        self.assertEqual(cfg.buy_fee_rate, .005)
        self.assertEqual(cfg.sell_fee_rate, .005)
        self.assertEqual(OFFICIAL_SCOPE, ("R1g","R2a","R3a","R4a","R5a","R6a","R7b"))

    def test_participation_requires_trade_volume_and_exposure(self):
        self.assertFalse(evaluate_participation(0, 100, 2000).qualified)
        self.assertFalse(evaluate_participation(1, 49.99, 2000).qualified)
        self.assertFalse(evaluate_participation(1, 50, 999.99).qualified)
        self.assertTrue(evaluate_participation(1, 50, 1000).qualified)

    def test_no_trade_is_forfeit(self):
        a = CompetitorResult("A50-01", 1, 0, False, 0)
        b = CompetitorResult("A50-02", 64, -1, False, 1)
        decision = decide_match(a, b, "R2a")
        self.assertEqual(decision.winner_id, "A50-02")
        self.assertIn("FORFEIT", decision.reason)

    def test_tie_goes_to_higher_seed(self):
        a = CompetitorResult("A50-01", 1, 2, True, 1)
        b = CompetitorResult("A50-02", 64, 2, True, 1)
        self.assertEqual(decide_match(a, b, "R2a").winner_id, "A50-01")

    def test_quarterfinal_requires_profit_and_qualification(self):
        a = CompetitorResult("A50-01", 1, 0.2, False, 1)
        b = CompetitorResult("A50-02", 2, 0.1, True, 1)
        self.assertEqual(decide_match(a, b, "R5a").winner_id, "A50-02")

    def test_64_seed_gap_is_explicitly_blocked(self):
        ready, message = knockout_readiness(50)
        self.assertFalse(ready)
        self.assertIn("64", message)
        self.assertTrue(knockout_readiness(64)[0])

if __name__ == "__main__":
    unittest.main()

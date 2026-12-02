import unittest

from arena50.catalog import BOT_CATALOG, BOT_NAMES, validate_catalog
from arena50.config import Arena50Config, OFFICIAL_SCOPE, ROUND_ENTRANTS, ROUND_ADVANCERS, knockout_readiness
from arena50.bracket import build_opening_round_bracket, build_subsequent_round_bracket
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
        self.assertIsNone(decision.winner_id)
        self.assertEqual(decision.reason, "DOUBLE_FORFEIT_PARTICIPATION_FLOOR_NOT_MET")

    def test_tie_goes_to_higher_seed(self):
        a = CompetitorResult("A50-01", 1, 2, True, 1)
        b = CompetitorResult("A50-02", 64, 2, True, 1)
        self.assertEqual(decide_match(a, b, "R2a").winner_id, "A50-01")

    def test_quarterfinal_requires_profit_and_qualification(self):
        a = CompetitorResult("A50-01", 1, 0.2, False, 1)
        b = CompetitorResult("A50-02", 2, 0.1, True, 1)
        self.assertEqual(decide_match(a, b, "R5a").winner_id, "A50-02")

    def test_50_seed_bracket_readiness_and_progression(self):
        ready, message = knockout_readiness(50)
        self.assertTrue(ready, message)
        self.assertIn("14 first-round byes", message)
        self.assertFalse(knockout_readiness(64)[0])
        self.assertEqual(ROUND_ENTRANTS, (50, 32, 16, 8, 4, 2))
        self.assertEqual(ROUND_ADVANCERS, (32, 16, 8, 4, 2, 1))

    def test_opening_bracket_has_14_byes_18_matches_and_32_slots(self):
        ids = [f"A50-{i:02d}" for i in range(1, 51)]
        bracket = build_opening_round_bracket(ids)
        self.assertEqual(bracket["bye_count"], 14)
        self.assertEqual(bracket["match_count"], 18)
        self.assertEqual(bracket["advancing_slots"], 32)
        self.assertEqual([row["bot_id"] for row in bracket["byes"]], ids[:14])
        self.assertEqual((bracket["matches"][0]["seed_a"],
                          bracket["matches"][0]["seed_b"]), (15, 50))
        self.assertEqual((bracket["matches"][-1]["seed_a"],
                          bracket["matches"][-1]["seed_b"]), (32, 33))
        participants = [row["bot_id"] for row in bracket["byes"]]
        participants += [match[key] for match in bracket["matches"] for key in ("bot_a", "bot_b")]
        self.assertEqual(set(participants), set(ids))
        self.assertEqual(len(participants), 50)
        self.assertTrue(bracket["bye_participation_required"])
        self.assertTrue(bracket["all_competitors_trade_each_round"])

    def test_opening_bracket_rejects_non_catalog_competitors(self):
        ids = [f"A50-{i:02d}" for i in range(1, 51)]
        ids[-1] = "OUTSIDE-BOT"
        with self.assertRaisesRegex(ValueError, "exact ARENA 50 catalog"):
            build_opening_round_bracket(ids)

    def test_subsequent_round_pairings_preserve_seed_order(self):
        competitors = [{"bot_id": f"A50-{i:02d}", "seed": i} for i in range(1, 33)]
        bracket = build_subsequent_round_bracket("R3a", competitors)
        self.assertEqual(bracket["entrant_count"], 32)
        self.assertEqual(bracket["match_count"], 16)
        self.assertEqual((bracket["matches"][0]["seed_a"],
                          bracket["matches"][0]["seed_b"]), (1, 32))
        self.assertEqual((bracket["matches"][-1]["seed_a"],
                          bracket["matches"][-1]["seed_b"]), (16, 17))

    def test_subsequent_round_rejects_wrong_field_or_duplicate_seeds(self):
        with self.assertRaisesRegex(ValueError, "exactly 32"):
            build_subsequent_round_bracket("R3a", [])
        competitors = [{"bot_id": f"A50-{i:02d}", "seed": i} for i in range(1, 33)]
        competitors[-1]["seed"] = 1
        with self.assertRaisesRegex(ValueError, "seeds must be unique"):
            build_subsequent_round_bracket("R3a", competitors)

    def test_opening_bracket_rejects_missing_or_duplicate_seeds(self):
        with self.assertRaisesRegex(ValueError, "exactly 50"):
            build_opening_round_bracket(["A50-01"] * 49)
        ids = [f"A50-{i:02d}" for i in range(1, 51)]
        ids[-1] = ids[0]
        with self.assertRaisesRegex(ValueError, "unique"):
            build_opening_round_bracket(ids)

if __name__ == "__main__":
    unittest.main()

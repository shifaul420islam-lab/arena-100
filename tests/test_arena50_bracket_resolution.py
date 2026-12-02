import unittest

from arena50.bracket import (
    build_opening_round_bracket,
    build_subsequent_round_bracket,
    resolve_opening_round,
    resolve_subsequent_round,
)
from arena50.scoring import CompetitorResult


class BracketResolutionTests(unittest.TestCase):
    def setUp(self):
        self.ids = [f"A50-{i:02d}" for i in range(1, 51)]
        self.bracket = build_opening_round_bracket(self.ids)
        self.results = {
            bot_id: CompetitorResult(
                bot_id=bot_id,
                seed=seed,
                pnl_usd=100.0 - seed,
                qualified=True,
                completed_round_trips=1,
            )
            for seed, bot_id in enumerate(self.ids, 1)
        }

    def test_opening_round_resolves_14_qualified_byes_and_18_matches(self):
        resolved = resolve_opening_round(self.bracket, self.results)
        self.assertEqual(resolved["advancing_count"], 32)
        self.assertEqual(len(resolved["bye_outcomes"]), 14)
        self.assertEqual(len(resolved["match_outcomes"]), 18)
        self.assertTrue(resolved["ready_for_R3a"])
        self.assertEqual(
            [row["seed"] for row in resolved["advancing_competitors"]],
            list(range(1, 33)),
        )

    def test_unqualified_bye_does_not_advance(self):
        self.results["A50-01"] = CompetitorResult("A50-01", 1, 99.0, False, 1)
        resolved = resolve_opening_round(self.bracket, self.results)
        self.assertEqual(resolved["advancing_count"], 31)
        self.assertFalse(resolved["ready_for_R3a"])
        self.assertIn("A50-01", resolved["eliminated_bot_ids"])

    def test_subsequent_round_uses_settled_pnl_and_carries_seed(self):
        opening = resolve_opening_round(self.bracket, self.results)
        next_bracket = build_subsequent_round_bracket(
            "R3a", opening["advancing_competitors"]
        )
        resolved = resolve_subsequent_round(next_bracket, self.results)
        self.assertEqual(resolved["advancing_count"], 16)
        self.assertTrue(resolved["ready_for_next_round"])
        self.assertEqual(len(resolved["match_outcomes"]), 16)

    def test_round_resolution_requires_all_50_results(self):
        with self.assertRaisesRegex(ValueError, "all 50"):
            resolve_opening_round(self.bracket, {"A50-01": self.results["A50-01"]})

    def test_round_resolution_rejects_duplicate_seed_ranks(self):
        self.results["A50-02"] = CompetitorResult("A50-02", 1, 98.0, True, 1)
        with self.assertRaisesRegex(ValueError, "unique verified seed ranks"):
            resolve_opening_round(self.bracket, self.results)


if __name__ == "__main__":
    unittest.main()

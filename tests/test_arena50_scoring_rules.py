import unittest

from arena50.scoring import CompetitorResult, decide_match


class MatchParticipationFloorTests(unittest.TestCase):
    def result(self, bot_id, seed, pnl=0.0, qualified=True, trips=1):
        return CompetitorResult(
            bot_id=bot_id,
            seed=seed,
            pnl_usd=pnl,
            qualified=qualified,
            completed_round_trips=trips,
        )

    def test_unqualified_bot_forfeits_before_quarterfinals(self):
        decision = decide_match(
            self.result("A50-01", 1, pnl=8.0, qualified=False),
            self.result("A50-02", 2, pnl=1.0, qualified=True),
            "R2a",
        )
        self.assertEqual(decision.winner_id, "A50-02")
        self.assertEqual(decision.loser_id, "A50-01")
        self.assertEqual(decision.reason, "A_FORFEIT_PARTICIPATION_FLOOR_NOT_MET")

    def test_both_unqualified_bots_cannot_advance(self):
        decision = decide_match(
            self.result("A50-01", 1, pnl=8.0, qualified=False),
            self.result("A50-02", 2, pnl=1.0, qualified=False),
            "R3a",
        )
        self.assertIsNone(decision.winner_id)
        self.assertEqual(decision.reason, "DOUBLE_FORFEIT_PARTICIPATION_FLOOR_NOT_MET")

    def test_qualified_bots_still_compare_net_pnl(self):
        decision = decide_match(
            self.result("A50-01", 1, pnl=2.0),
            self.result("A50-02", 2, pnl=3.0),
            "R4a",
        )
        self.assertEqual(decision.winner_id, "A50-02")
        self.assertEqual(decision.reason, "HIGHER_ROUND_PNL")

    def test_qualified_exact_tie_goes_to_higher_seed(self):
        decision = decide_match(
            self.result("A50-01", 1, pnl=2.0),
            self.result("A50-02", 2, pnl=2.0),
            "R4a",
        )
        self.assertEqual(decision.winner_id, "A50-01")
        self.assertEqual(decision.reason, "PNL_TIE_HIGHER_SEED")

    def test_quarterfinal_winner_must_be_profitable(self):
        decision = decide_match(
            self.result("A50-01", 1, pnl=-0.1),
            self.result("A50-02", 2, pnl=0.0),
            "R5a",
        )
        self.assertIsNone(decision.winner_id)
        self.assertEqual(decision.reason, "NO_PROFITABLE_QUALIFIED_WINNER")


if __name__ == "__main__":
    unittest.main()

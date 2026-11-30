import unittest
from arena100.config import TournamentConfig
from arena100.qualification import evaluate_qualification
from arena100.models import RoundResult
from arena100.scoring import winner, official_total
from arena100.bracket import SeededBot, accept_r1g_seeds, first_knockout_pairings
from arena100.audit import initial_audit_status

class FoundationTests(unittest.TestCase):
    def test_config_is_canonical(self):
        c = TournamentConfig()
        self.assertEqual(c.bot_slots, 100)
        self.assertEqual(c.starting_cash, 1000)
        self.assertEqual(c.observation_seconds, 20)

    def test_both_qualification_conditions_required(self):
        self.assertTrue(evaluate_qualification(100, 1000).qualified)
        self.assertFalse(evaluate_qualification(99.99, 1000).qualified)
        self.assertFalse(evaluate_qualification(100, 999.99).qualified)

    def test_qualifier_seeding_and_pairings(self):
        bots = [SeededBot(f"bot-{i}", 0, float(i)) for i in range(73)]
        seeded = accept_r1g_seeds(bots)
        self.assertEqual(seeded[0].r1g_pnl, 72)
        self.assertEqual(seeded[-1].seed, 64)
        pairs = first_knockout_pairings(seeded)
        self.assertEqual(len(pairs), 32)
        self.assertEqual((pairs[0][0].seed, pairs[0][1].seed), (1, 64))

    def test_r1g_requires_73(self):
        with self.assertRaises(ValueError):
            accept_r1g_seeds([])

    def test_ordinary_round_higher_pnl_wins(self):
        a = RoundResult("a", "R2a", 1, ending_equity=1010, qualified=True)
        b = RoundResult("b", "R2a", 2, ending_equity=1005, qualified=True)
        self.assertIs(winner(a, b), a)

    def test_unqualified_bot_forfeits(self):
        a = RoundResult("a", "R2a", 1, ending_equity=1100, qualified=False)
        b = RoundResult("b", "R2a", 2, ending_equity=1001, qualified=True)
        self.assertIs(winner(a, b), b)

    def test_tie_goes_to_better_seed(self):
        a = RoundResult("a", "R2a", 8, ending_equity=1001, qualified=True)
        b = RoundResult("b", "R2a", 3, ending_equity=1001, qualified=True)
        self.assertIs(winner(a, b), b)

    def test_quarterfinal_requires_profitable_qualifier(self):
        a = RoundResult("a", "R5a", 1, ending_equity=1020, qualified=True)
        b = RoundResult("b", "R5a", 2, ending_equity=1100, qualified=False)
        self.assertIs(winner(a, b), a)

    def test_no_qf_winner_if_both_fail(self):
        a = RoundResult("a", "R5a", 1, ending_equity=1010, qualified=False)
        b = RoundResult("b", "R5a", 2, ending_equity=990, qualified=True)
        with self.assertRaises(ValueError):
            winner(a, b)

    def test_round_pnl_is_not_compounded(self):
        a = RoundResult("a", "R1g", None, starting_cash=1000, ending_equity=1010)
        b = RoundResult("a", "R2a", 1, starting_cash=1000, ending_equity=1020)
        self.assertEqual(official_total([a, b]), 30)

    def test_audit_status_is_explicit(self):
        status = initial_audit_status()
        self.assertEqual(set(status["audit_gates"].values()), {"FAIL"})
        self.assertEqual(set(status["ledger_integrity"].values()), {"PASS"})

if __name__ == "__main__":
    unittest.main()

import unittest
from arena50.paper import PaperAccount, PaperTradingError, new_round_accounts


class Arena50PaperLedgerTests(unittest.TestCase):
    def test_fresh_100_dollar_accounts_for_all_50_bots(self):
        ids = [f"A50-{i:02d}" for i in range(1, 51)]
        accounts = new_round_accounts(ids, "R2a")
        self.assertEqual(len(accounts), 50)
        self.assertTrue(all(a.cash == 100 for a in accounts.values()))
        next_round = new_round_accounts(ids, "R3a")
        self.assertTrue(all(a.cash == 100 and not a.trades for a in next_round.values()))

    def test_buy_and_sell_fees_and_realized_pnl(self):
        a = PaperAccount("A50-01", "R2a")
        buy = a.buy("ABC", 10, 50, "2026-12-02T00:00:00+00:00")
        self.assertAlmostEqual(buy.fee_usd, .25)
        self.assertAlmostEqual(a.cash, 49.75)
        sell = a.sell("ABC", 11, "2026-12-02T00:10:00+00:00")
        self.assertAlmostEqual(sell.fee_usd, .275)
        self.assertAlmostEqual(sell.realized_pnl_usd, 4.475)
        self.assertEqual(a.completed_round_trips, 1)
        self.assertAlmostEqual(a.cash, 104.475)

    def test_exposure_integrates_position_value_over_time(self):
        a = PaperAccount("A50-01", "R2a")
        a.buy("ABC", 10, 20, "2026-12-02T00:00:00+00:00")
        a.mark({"ABC": 12}, "2026-12-02T00:05:00+00:00")
        self.assertAlmostEqual(a.dollar_minutes, 100)
        a.sell("ABC", 12, "2026-12-02T00:10:00+00:00")
        self.assertAlmostEqual(a.dollar_minutes, 220)

    def test_network_fees_are_explicit_not_guessed(self):
        a = PaperAccount("A50-01", "R2a")
        a.buy("ABC", 10, 20, "2026-12-02T00:00:00+00:00", network_fee_usd=.03)
        a.sell("ABC", 10, "2026-12-02T00:01:00+00:00", network_fee_usd=.04)
        self.assertAlmostEqual(a.network_fees_paid_usd, .07)

    def test_reject_overspend_and_real_execution_not_available(self):
        a = PaperAccount("A50-01", "R2a")
        with self.assertRaises(PaperTradingError):
            a.buy("ABC", 1, 100, "2026-12-02T00:00:00+00:00")
        with self.assertRaises(PaperTradingError):
            PaperAccount("A50-01", "R2a", starting_cash=1000)

    def test_no_synthetic_trades(self):
        a = PaperAccount("A50-01", "R2a")
        self.assertEqual(a.trades, [])
        self.assertEqual(a.completed_round_trips, 0)
        self.assertEqual(a.summary()["round_pnl_usd"], 0)


if __name__ == "__main__":
    unittest.main()

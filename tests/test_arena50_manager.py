import unittest
from arena50.catalog import BOT_CATALOG
from arena50.paper import new_round_accounts
from arena50.manager import Arena50PaperManager
from arena100.strategies import MarketSnapshot


def snap(**changes):
    d = dict(close=100.0, ema_fast=102.0, ema_slow=100.0, ema_long=95.0,
             rsi=48.0, volume_ratio=2.5, adx=28.0, atr_pct=1.0,
             macd_hist=.5, breakout_pct=.8, vwap_gap_pct=.3,
             momentum_15m=.8, momentum_1h=.7, momentum_4h=.6,
             bb_percent_b=.7, range_position=.85, trend_strength=28.0,
             spread_pct=.03)
    d.update(changes)
    return MarketSnapshot(**d)


class Arena50ManagerTests(unittest.TestCase):
    def setUp(self):
        self.accounts = new_round_accounts([b.bot_id for b in BOT_CATALOG], "R2a")
        self.manager = Arena50PaperManager(self.accounts)

    def test_processes_all_50_without_fabricating_hold_entries(self):
        weak = snap(ema_fast=90, ema_slow=100, ema_long=110,
                    volume_ratio=.1, momentum_15m=-.5, momentum_1h=-.5,
                    momentum_4h=-.5, breakout_pct=0, rsi=95,
                    bb_percent_b=1, range_position=.1, trend_strength=5)
        rows = self.manager.process_snapshot("ABC/USDT", weak,
                                             "2026-12-02T00:00:00+00:00")
        self.assertEqual(len(rows), 50)
        self.assertTrue(all(r.action == "HOLD" for r in rows))
        self.assertTrue(all(not a.trades for a in self.accounts.values()))

    def test_valid_signals_create_only_paper_buys(self):
        rows = self.manager.process_snapshot("ABC/USDT", snap(),
                                             "2026-12-02T00:00:00+00:00")
        buys = [r for r in rows if r.action == "BUY"]
        self.assertGreater(len(buys), 0)
        self.assertTrue(all(self.accounts[r.bot_id].trades[0].side == "BUY"
                            for r in buys))
        self.assertTrue(all(r.action in ("BUY", "HOLD") for r in rows))

    def test_existing_position_is_managed_before_new_entry(self):
        first = self.manager.process_snapshot("ABC/USDT", snap(),
                                              "2026-12-02T00:00:00+00:00")
        bot = next((r.bot_id for r in first if r.action == "BUY"), None)
        if bot is None:
            self.skipTest("No BUY candidate in test snapshot")
        # Strong price rise should hit the fixed take-profit, with exit first.
        second = self.manager.process_snapshot(
            "ABC/USDT", snap(close=103.0, ema_fast=104.0),
            "2026-12-02T00:05:00+00:00")
        result = next(r for r in second if r.bot_id == bot)
        self.assertEqual(result.action, "SELL")
        self.assertEqual(self.accounts[bot].completed_round_trips, 1)


if __name__ == "__main__":
    unittest.main()

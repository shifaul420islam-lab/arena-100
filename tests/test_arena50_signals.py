import unittest
from arena50.catalog import BOT_CATALOG
from arena50.paper import new_round_accounts
from arena50.signals import evaluate_competitors, execute_paper_entry, size_entry
from arena100.strategies import MarketSnapshot, evaluate_entry


def market(**changes):
    values = dict(
        close=100.0, ema_fast=102.0, ema_slow=100.0, ema_long=95.0,
        rsi=48.0, volume_ratio=2.5, adx=28.0, atr_pct=1.0,
        macd_hist=0.5, breakout_pct=0.8, vwap_gap_pct=0.3,
        momentum_15m=0.8, momentum_1h=0.7, momentum_4h=0.6,
        bb_percent_b=0.7, range_position=0.85, trend_strength=28.0,
        spread_pct=0.03,
    )
    values.update(changes)
    return MarketSnapshot(**values)


class Arena50SignalTests(unittest.TestCase):
    def test_signal_adapter_evaluates_exactly_50_independent_profiles(self):
        accounts = new_round_accounts([b.bot_id for b in BOT_CATALOG], "R2a")
        decisions = evaluate_competitors("ABC/USDT", market(), accounts)
        self.assertEqual(len(decisions), 50)
        self.assertEqual(len({d.bot_id for d in decisions}), 50)
        self.assertTrue(all(d.action in ("BUY", "HOLD") for d in decisions))

    def test_no_signal_is_not_forced_into_a_trade(self):
        accounts = new_round_accounts([b.bot_id for b in BOT_CATALOG], "R2a")
        weak = market(ema_fast=90, ema_slow=100, ema_long=110,
                      volume_ratio=.1, momentum_15m=-.5, momentum_1h=-.5,
                      momentum_4h=-.5, breakout_pct=0, rsi=95,
                      bb_percent_b=1, range_position=.1, trend_strength=5)
        decisions = evaluate_competitors("ABC/USDT", weak, accounts)
        self.assertTrue(all(d.action == "HOLD" for d in decisions))
        self.assertTrue(all(not a.trades for a in accounts.values()))

    def test_risk_position_and_cash_caps(self):
        spec = BOT_CATALOG[0]
        signal = evaluate_entry(spec, market())
        gross, risk = size_entry(spec, signal, 100, 100, 100)
        self.assertGreater(gross, 0)
        self.assertLessEqual(gross, 40.0)
        self.assertLessEqual(gross * .005 + gross, 100)
        self.assertGreater(risk, 0)

    def test_entry_records_only_paper_buy_with_stop_and_target(self):
        accounts = new_round_accounts([b.bot_id for b in BOT_CATALOG], "R2a")
        decisions = evaluate_competitors("ABC/USDT", market(), accounts)
        candidate = next((d for d in decisions if d.action == "BUY"), None)
        if candidate is None:
            self.skipTest("This snapshot produced no valid strategy entry")
        trade = execute_paper_entry(candidate, accounts[candidate.bot_id],
                                     "2026-12-02T00:00:00+00:00")
        self.assertEqual(trade.side, "BUY")
        self.assertLess(candidate.stop_price, candidate.reference_price)
        self.assertGreater(candidate.target_price, candidate.reference_price)

    def test_spread_above_each_strategy_ceiling_blocks_signal(self):
        spec = BOT_CATALOG[0]
        snap = market(spread_pct=100)
        self.assertEqual(evaluate_entry(spec, snap).action, "HOLD")


if __name__ == "__main__":
    unittest.main()

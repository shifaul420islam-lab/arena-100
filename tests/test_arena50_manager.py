import unittest

from arena100.quote_validation import ExecutableQuote
from arena50.catalog import BOT_CATALOG
from arena50.paper import new_round_accounts
from arena50.manager import Arena50PaperManager, _market_strength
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


def quote(timestamp, bid=100.0, ask=100.03, market_id="eth:pool"):
    return ExecutableQuote(
        market_id=market_id, chain_id="ethereum",
        base_address="0xbase", quote_address="0xquote",
        base_symbol="ABC", quote_symbol="USDC",
        bid_price=bid, ask_price=ask, notional_usd=100.0,
        observed_at_seconds=timestamp, provider="fixture",
    )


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
        second = self.manager.process_snapshot(
            "ABC/USDT", snap(close=103.0, ema_fast=104.0),
            "2026-12-02T00:05:00+00:00")
        result = next(r for r in second if r.bot_id == bot)
        self.assertEqual(result.action, "SELL")
        self.assertEqual(self.accounts[bot].completed_round_trips, 1)

    def test_executable_quote_uses_ask_for_entry(self):
        ts = "2026-12-02T00:00:00+00:00"
        epoch = 1796169600
        q = quote(epoch, bid=100.0, ask=100.03)
        market = snap(spread_pct=q.spread_pct)
        rows = self.manager.process_snapshot(
            "ABC/USDT", market, ts, quote=q, market_id="eth:pool"
        )
        bot = next(r.bot_id for r in rows if r.action == "BUY")
        self.assertAlmostEqual(self.accounts[bot].trades[0].price, 100.03)

    def test_executable_quote_uses_bid_for_exit(self):
        ts1 = "2026-12-02T00:00:00+00:00"
        ts2 = "2026-12-02T00:05:00+00:00"
        epoch1, epoch2 = 1796169600, 1796169900
        q1 = quote(epoch1, bid=100.0, ask=100.03)
        m1 = snap(spread_pct=q1.spread_pct)
        first = self.manager.process_snapshot(
            "ABC/USDT", m1, ts1, quote=q1, market_id="eth:pool"
        )
        bot = next(r.bot_id for r in first if r.action == "BUY")
        q2 = quote(epoch2, bid=103.0, ask=103.03)
        # Candle close deliberately differs from the executable bid.
        m2 = snap(close=105.0, ema_fast=104.0, spread_pct=q2.spread_pct)
        second = self.manager.process_snapshot(
            "ABC/USDT", m2, ts2, quote=q2, market_id="eth:pool"
        )
        self.assertEqual(next(r.action for r in second if r.bot_id == bot), "SELL")
        self.assertAlmostEqual(self.accounts[bot].trades[-1].price, 103.0)

    def test_every_bot_evaluates_every_coin_and_can_share_the_same_coin(self):
        weak = snap(ema_fast=90, ema_slow=100, ema_long=110,
                    volume_ratio=.1, momentum_15m=-.5, momentum_1h=-.5,
                    momentum_4h=-.5, breakout_pct=0, rsi=95,
                    bb_percent_b=1, range_position=.1, trend_strength=5)
        q1 = quote(1796169600, market_id="chain:pool-a")
        q2 = quote(1796169600, market_id="chain:pool-b")
        good = snap(spread_pct=q2.spread_pct)
        items = [
            __import__("types").SimpleNamespace(
                symbol="COIN-A/USDC", snapshot=snap(spread_pct=q1.spread_pct, ema_fast=90, ema_slow=100, ema_long=110, volume_ratio=.1, momentum_15m=-.5, momentum_1h=-.5, momentum_4h=-.5, breakout_pct=0, rsi=95, bb_percent_b=1, range_position=.1, trend_strength=5), quote=q1,
                quote_market_id=q1.market_id),
            __import__("types").SimpleNamespace(
                symbol="COIN-B/USDT", snapshot=good, quote=q2,
                quote_market_id=q2.market_id),
        ]
        rows = self.manager.process_market_universe(
            items, "2026-12-02T00:00:00+00:00")
        self.assertEqual(len(rows), 100)
        self.assertEqual(len({(row.bot_id, row.symbol) for row in rows}), 100)
        self.assertEqual(sum(row.symbol == "COIN-A/USDC" for row in rows), 50)
        self.assertEqual(sum(row.symbol == "COIN-B/USDT" for row in rows), 50)
        self.assertTrue(all(row.symbol == "COIN-B/USDT" for row in rows
                            if row.action == "BUY"))
        self.assertTrue(any(row.action == "BUY" for row in rows))

    def test_bot_can_hold_multiple_coins_and_same_coin_can_be_bought_by_many(self):
        q1 = quote(1796169600, market_id="chain:pool-one")
        q2 = quote(1796169600, market_id="chain:pool-two")
        good1 = snap(spread_pct=q1.spread_pct)
        good2 = snap(spread_pct=q2.spread_pct)
        items = [
            __import__("types").SimpleNamespace(
                symbol="COIN-ONE/USDC", snapshot=good1, quote=q1,
                quote_market_id=q1.market_id),
            __import__("types").SimpleNamespace(
                symbol="COIN-TWO/USDC", snapshot=good2, quote=q2,
                quote_market_id=q2.market_id),
        ]
        rows = self.manager.process_market_universe(
            items, "2026-12-02T00:00:00+00:00")
        self.assertEqual(len(rows), 100)
        self.assertEqual(len({(row.bot_id, row.symbol) for row in rows}), 100)
        for symbol in ("COIN-ONE/USDC", "COIN-TWO/USDC"):
            buys = [row for row in rows if row.symbol == symbol and row.action == "BUY"]
            self.assertGreater(len(buys), 0)
        shared_buyers = {
            row.bot_id for row in rows
            if row.action == "BUY" and row.symbol == "COIN-ONE/USDC"
        } & {
            row.bot_id for row in rows
            if row.action == "BUY" and row.symbol == "COIN-TWO/USDC"
        }
        self.assertTrue(shared_buyers)
        self.assertTrue(any(
            len(self.accounts[bot_id].positions) == 2 for bot_id in shared_buyers
        ))

    def test_market_ranking_is_strategy_specific_not_shared(self):
        trend_bot = next(bot for bot in BOT_CATALOG if bot.family == "trend")
        momentum_bot = next(bot for bot in BOT_CATALOG if bot.family == "momentum")
        trend_market = snap(
            ema_fast=110, ema_slow=100, ema_long=90, adx=45,
            momentum_15m=0.1, macd_hist=0.1, rsi=55,
            volume_ratio=1.5, breakout_pct=0.4,
        )
        momentum_market = snap(
            ema_fast=100.1, ema_slow=100, ema_long=90, adx=20,
            momentum_15m=2.5, macd_hist=2.0, rsi=35,
            volume_ratio=4.0, breakout_pct=1.5,
        )
        self.assertGreater(
            _market_strength(trend_bot, trend_market),
            _market_strength(trend_bot, momentum_market),
        )
        self.assertGreater(
            _market_strength(momentum_bot, momentum_market),
            _market_strength(momentum_bot, trend_market),
        )

    def test_rejects_mismatched_market_quote(self):
        with self.assertRaisesRegex(ValueError, "market_id"):
            self.manager.process_snapshot(
                "ABC/USDT", snap(), "2026-12-02T00:00:00+00:00",
                quote=quote(1796169600, market_id="wrong"),
                market_id="eth:pool"
            )


    def test_charges_distinct_buy_and_sell_network_fees(self):
        ts1 = "2026-12-02T00:00:00+00:00"
        ts2 = "2026-12-02T00:05:00+00:00"
        q1 = quote(1796169600, bid=100.0, ask=100.03)
        first = self.manager.process_snapshot(
            "ABC/USDT", snap(spread_pct=q1.spread_pct), ts1,
            network_fee_buy_usd=0.11, network_fee_sell_usd=0.23,
            quote=q1, market_id="eth:pool",
        )
        bot = next(row.bot_id for row in first if row.action == "BUY")
        buy_trade = self.accounts[bot].trades[0]
        self.assertAlmostEqual(buy_trade.network_fee_usd, 0.11)
        q2 = quote(1796169900, bid=103.0, ask=103.03)
        second = self.manager.process_snapshot(
            "ABC/USDT", snap(close=103.0, ema_fast=104.0,
                              spread_pct=q2.spread_pct), ts2,
            network_fee_buy_usd=0.11, network_fee_sell_usd=0.23,
            quote=q2, market_id="eth:pool",
        )
        self.assertEqual(next(row.action for row in second if row.bot_id == bot), "SELL")
        self.assertAlmostEqual(self.accounts[bot].trades[-1].network_fee_usd, 0.23)


if __name__ == "__main__":
    unittest.main()

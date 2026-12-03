import unittest
from types import SimpleNamespace
from datetime import datetime

from arena100.quote_validation import ExecutableQuote
from arena100.strategies import MarketSnapshot
from arena50.catalog import BOT_CATALOG
from arena50.paper import new_round_accounts
from arena50.round_runner import Arena50RoundSession
from arena50.ledger import RoundLedger


START = "2026-12-02T00:00:00+00:00"
START_EPOCH = int(datetime.fromisoformat(START).timestamp())
MARKET_ID = "1inch-route:ethereum:base:usdc"


def market(**changes):
    values = dict(
        close=100.0, ema_fast=90.0, ema_slow=100.0, ema_long=110.0,
        rsi=95.0, volume_ratio=.1, adx=5.0, atr_pct=1.0,
        macd_hist=-.5, breakout_pct=0.0, vwap_gap_pct=-1.0,
        momentum_15m=-.5, momentum_1h=-.5, momentum_4h=-.5,
        bb_percent_b=1.0, range_position=.1, trend_strength=5.0,
        spread_pct=.0299955,
    )
    values.update(changes)
    return MarketSnapshot(**values)


def bundle(symbol="TOKEN/USDC", timestamp=START_EPOCH, bid=100.0, ask=100.03):
    quote = ExecutableQuote(
        market_id=MARKET_ID, chain_id="ethereum",
        base_address="base", quote_address="usdc",
        base_symbol="TOKEN", quote_symbol="USDC",
        bid_price=bid, ask_price=ask, notional_usd=100.0,
        observed_at_seconds=timestamp, provider="test",
    )
    snap = market(spread_pct=quote.spread_pct)
    return SimpleNamespace(
        symbol=symbol, quote=quote, snapshot=snap,
        quote_market_id=quote.market_id,
    )


class Arena50RoundRunnerTests(unittest.TestCase):
    def setUp(self):
        self.accounts = new_round_accounts([b.bot_id for b in BOT_CATALOG], "R2a")
        self.session = Arena50RoundSession("R2a", START, self.accounts)

    def test_tick_processes_all_50_without_forcing_trades_and_records_ledger(self):
        rows = self.session.process_tick(START, [bundle()])
        self.assertEqual(len(rows), 50)
        self.assertTrue(all(row.action == "HOLD" for row in rows))
        self.assertEqual(self.session.tick_count, 1)
        self.assertTrue(all(not account.trades for account in self.accounts.values()))
        valid, message = RoundLedger.verify_jsonl(self.session.ledger.to_jsonl())
        self.assertTrue(valid, message)
        self.assertEqual(len(self.session.ledger.events), 1)

    def test_tick_allows_each_bot_to_choose_from_multiple_coins(self):
        weak_bundle = bundle("COIN-A/USDC")
        good_snapshot = market(
            ema_fast=102.0, ema_slow=100.0, ema_long=95.0,
            rsi=48.0, volume_ratio=2.5, adx=28.0, macd_hist=.5,
            breakout_pct=.8, vwap_gap_pct=.3, momentum_15m=.8,
            momentum_1h=.7, momentum_4h=.6, bb_percent_b=.7,
            range_position=.85, trend_strength=28.0,
            spread_pct=weak_bundle.quote.spread_pct,
        )
        good_bundle = SimpleNamespace(
            symbol="COIN-B/USDT", quote=weak_bundle.quote,
            snapshot=good_snapshot,
            quote_market_id=weak_bundle.quote_market_id,
        )
        rows = self.session.process_tick(START, [weak_bundle, good_bundle])
        self.assertEqual(len(rows), 100)
        self.assertEqual(len({(row.bot_id, row.symbol) for row in rows}), 100)
        self.assertTrue(any(row.action == "BUY" and row.symbol == "COIN-B/USDT"
                            for row in rows))
        self.assertFalse(any(row.action == "BUY" and row.symbol == "COIN-A/USDC"
                             for row in rows))

    def test_tick_allows_same_bot_to_open_multiple_qualifying_coins(self):
        first = bundle("COIN-A/USDC")
        second = bundle("COIN-B/USDC")
        strong = market(
            ema_fast=102.0, ema_slow=100.0, ema_long=95.0,
            rsi=48.0, volume_ratio=2.5, adx=28.0, macd_hist=.5,
            breakout_pct=.8, vwap_gap_pct=.3, momentum_15m=.8,
            momentum_1h=.7, momentum_4h=.6, bb_percent_b=.7,
            range_position=.85, trend_strength=28.0,
            spread_pct=first.quote.spread_pct,
        )
        first = SimpleNamespace(**{**first.__dict__, "snapshot": strong})
        second = SimpleNamespace(**{**second.__dict__, "snapshot": strong})
        rows = self.session.process_tick(START, [first, second])
        self.assertEqual(len(rows), 100)
        buyers_a = {row.bot_id for row in rows
                    if row.symbol == "COIN-A/USDC" and row.action == "BUY"}
        buyers_b = {row.bot_id for row in rows
                    if row.symbol == "COIN-B/USDC" and row.action == "BUY"}
        self.assertTrue(buyers_a)
        self.assertTrue(buyers_b)
        self.assertTrue(buyers_a & buyers_b)
        self.assertTrue(any(
            len(account.positions) == 2 for account in self.accounts.values()
        ))

    def test_rejects_ticks_less_than_20_seconds_apart(self):
        self.session.process_tick(START, [bundle()])
        with self.assertRaisesRegex(ValueError, "20 seconds"):
            self.session.process_tick(
                "2026-12-02T00:00:10+00:00",
                [bundle(timestamp=START_EPOCH + 10)],
            )

    def test_rejects_tick_after_round_end(self):
        with self.assertRaisesRegex(ValueError, "outside"):
            self.session.process_tick(
                "2026-12-02T01:00:20+00:00",
                [bundle(timestamp=START_EPOCH + 3620)],
            )

    def test_settlement_requires_full_60_minutes_and_returns_50_qualifications(self):
        with self.assertRaisesRegex(ValueError, "before"):
            self.session.settle("2026-12-02T00:59:59+00:00", [])
        result = self.session.settle("2026-12-02T01:00:00+00:00", [])
        self.assertEqual(len(result.bot_results), 50)
        self.assertTrue(all(not row.qualified for row in result.bot_results))
        self.assertTrue(all("NO_QUALIFYING_COMPLETED_TRADE" in row.qualification_reasons
                            for row in result.bot_results))
        self.assertEqual(self.session.ledger.events[-1]["event_type"], "ROUND_SETTLEMENT")
        valid, message = RoundLedger.verify_jsonl(self.session.ledger.to_jsonl())
        self.assertTrue(valid, message)

    def test_settlement_carries_verified_seed_and_net_pnl_for_bracket_resolution(self):
        seeded_ids = [bot.bot_id for bot in BOT_CATALOG]
        self.session.seed_identity = {
            "source_round": "R1g",
            "source_artifact": "SYNTHETIC TEST FIXTURE ONLY",
            "ranking_sha256": "0" * 64,
            "source_file": "synthetic-test-fixture.json",
            "source_file_sha256": "1" * 64,
            "seeded_bot_ids": seeded_ids,
        }
        settlement = self.session.settle("2026-12-02T01:00:00+00:00", [])
        by_bot = {row.bot_id: row for row in settlement.bot_results}
        self.assertEqual(len(by_bot), 50)
        self.assertEqual({row.seed for row in by_bot.values()}, set(range(1, 51)))
        self.assertTrue(all(isinstance(row.pnl_usd, float) for row in by_bot.values()))
        from arena50.bracket import resolve_opening_round
        from arena50.seeding import validate_r1g_seed_payload
        payload = {
            "source_round": "R1g",
            "source_artifact": "SYNTHETIC TEST FIXTURE ONLY",
            "rankings": [
                {"rank": rank, "bot_id": bot_id}
                for rank, bot_id in enumerate(seeded_ids, 1)
            ],
        }
        bracket = validate_r1g_seed_payload(payload)["bracket"]
        resolved = resolve_opening_round(bracket, by_bot)
        self.assertEqual(resolved["advancing_count"], 0)
        self.assertEqual(len(resolved["unresolved_matches"]), 18)

    def test_settlement_requires_final_bid_for_every_open_position(self):
        valid = market(
            close=100.0, ema_fast=102.0, ema_slow=100.0, ema_long=95.0,
            rsi=48.0, volume_ratio=2.5, adx=28.0, macd_hist=.5,
            breakout_pct=.8, vwap_gap_pct=.3, momentum_15m=.8,
            momentum_1h=.7, momentum_4h=.6, bb_percent_b=.7,
            range_position=.85, trend_strength=28.0,
        )
        first = bundle()
        first = SimpleNamespace(**{**first.__dict__, "snapshot": valid})
        rows = self.session.process_tick(START, [first])
        self.assertTrue(any(row.action == "BUY" for row in rows))
        event_types = [event["event_type"] for event in self.session.ledger.events]
        self.assertIn("PAPER_TRADE", event_types)
        with self.assertRaisesRegex(ValueError, "missing"):
            self.session.settle("2026-12-02T01:00:00+00:00", [])


if __name__ == "__main__":
    unittest.main()

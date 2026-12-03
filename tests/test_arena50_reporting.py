import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from types import SimpleNamespace

from arena100.quote_validation import ExecutableQuote
from arena100.strategies import MarketSnapshot
from arena50.catalog import BOT_CATALOG
from arena50.paper import new_round_accounts
from arena50.round_runner import Arena50RoundSession
from arena50.reporting import build_round_bundle, export_round_bundle


START = "2026-12-02T00:00:00+00:00"
EPOCH = int(datetime.fromisoformat(START).timestamp())
MARKET_ID = "1inch-route:ethereum:base:usdc"


def snapshot():
    return MarketSnapshot(
        close=100.0, ema_fast=90.0, ema_slow=100.0, ema_long=110.0,
        rsi=95.0, volume_ratio=.1, adx=5.0, atr_pct=1.0,
        macd_hist=-.5, breakout_pct=0.0, vwap_gap_pct=-1.0,
        momentum_15m=-.5, momentum_1h=-.5, momentum_4h=-.5,
        bb_percent_b=1.0, range_position=.1, trend_strength=5.0,
        spread_pct=.0299955,
    )


def bundle():
    quote = ExecutableQuote(
        market_id=MARKET_ID, chain_id="ethereum",
        base_address="base", quote_address="usdc",
        base_symbol="TOKEN", quote_symbol="USDC",
        bid_price=100.0, ask_price=100.03, notional_usd=100.0,
        observed_at_seconds=EPOCH, provider="test",
    )
    return SimpleNamespace(
        symbol="TOKEN/USDC", quote=quote, snapshot=snapshot(),
        quote_market_id=quote.market_id,
    )


class Arena50ReportingTests(unittest.TestCase):
    def setUp(self):
        accounts = new_round_accounts([b.bot_id for b in BOT_CATALOG], "R2a")
        self.session = Arena50RoundSession("R2a", START, accounts)
        self.session.seed_identity = {
            "source_round": "R1g",
            "source_artifact": "SYNTHETIC TEST FIXTURE ONLY",
            "ranking_sha256": "0" * 64,
            "source_file": "synthetic-test-fixture.json",
            "source_file_sha256": "1" * 64,
            "seeded_bot_ids": [bot.bot_id for bot in BOT_CATALOG],
        }
        self.session.process_tick(START, [bundle()])
        self.settlement = self.session.settle("2026-12-02T01:00:00+00:00", [])

    def test_report_contains_50_independent_100_dollar_accounts_and_audit(self):
        report = build_round_bundle(self.session, self.settlement)
        self.assertEqual(len(report["bot_results"]), 50)
        self.assertEqual({row["seed"] for row in report["bot_results"]}, set(range(1, 51)))
        self.assertTrue(all(isinstance(row["round_pnl_usd"], float) for row in report["bot_results"]))
        self.assertIsNotNone(report["bracket_resolution"])
        self.assertEqual(report["bracket_resolution"]["bracket"]["match_count"], 18)
        self.assertEqual(report["bracket_resolution"]["bracket"]["bye_count"], 14)
        self.assertEqual(report["bracket_resolution"]["resolution"]["advancing_count"], 0)
        self.assertEqual(len(report["bracket_resolution"]["resolution"]["unresolved_matches"]), 18)
        self.assertTrue(all(row["summary"]["starting_cash_usd"] == 100.0
                            for row in report["bot_results"]))
        self.assertEqual(report["ledger"]["integrity"], "PASS")
        self.assertEqual(report["ledger"]["event_count"], len(self.session.ledger.events))
        self.assertEqual(report["execution_model"]["type"], "MODELED_AGGREGATED_ROUTE_REFERENCE")
        self.assertFalse(report["execution_model"]["quote_is_exact_for_each_bot_order"])
        self.assertEqual(report["execution_model"]["quote_reference_notionals_usd"], [100.0])

    def test_export_writes_round_trades_and_jsonl(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = export_round_bundle(self.session, self.settlement, tmp)
            for path in paths.values():
                self.assertTrue(Path(path).exists())
            report = json.loads(Path(paths["round_report"]).read_text())
            self.assertEqual(report["round_id"], "R2a")
            self.assertEqual(len(report["bot_results"]), 50)
            valid, message = self.session.ledger.verify_jsonl(
                Path(paths["ledger"]).read_text()
            )
            self.assertTrue(valid, message)


    def test_trade_rows_carry_timestamp_matched_quote_provenance(self):
        accounts = new_round_accounts([b.bot_id for b in BOT_CATALOG], "R2a")
        session = Arena50RoundSession("R2a", START, accounts)
        quote = ExecutableQuote(
            market_id=MARKET_ID, chain_id="ethereum",
            base_address="base", quote_address="usdc",
            base_symbol="TOKEN", quote_symbol="USDC",
            bid_price=100.0, ask_price=100.03, notional_usd=35.0,
            observed_at_seconds=EPOCH, provider="1inch-test",
        )
        bullish = MarketSnapshot(
            close=100.0, ema_fast=102.0, ema_slow=100.0, ema_long=95.0,
            rsi=48.0, volume_ratio=2.5, adx=28.0, atr_pct=1.0,
            macd_hist=.5, breakout_pct=.8, vwap_gap_pct=.3,
            momentum_15m=.8, momentum_1h=.7, momentum_4h=.6,
            bb_percent_b=.7, range_position=.85, trend_strength=28.0,
            spread_pct=quote.spread_pct,
        )
        entry_bundle = SimpleNamespace(
            symbol="TOKEN/USDC", quote=quote, snapshot=bullish,
            quote_market_id=quote.market_id,
        )
        rows = session.process_tick(START, [entry_bundle])
        self.assertTrue(any(row.action == "BUY" for row in rows))
        final_quote = ExecutableQuote(
            market_id=MARKET_ID, chain_id="ethereum",
            base_address="base", quote_address="usdc",
            base_symbol="TOKEN", quote_symbol="USDC",
            bid_price=101.0, ask_price=101.03, notional_usd=35.0,
            observed_at_seconds=EPOCH + 3600, provider="1inch-test",
        )
        final_bundle = SimpleNamespace(
            symbol="TOKEN/USDC", quote=final_quote, snapshot=bullish,
            quote_market_id=final_quote.market_id,
        )
        settlement = session.settle(
            "2026-12-02T01:00:00+00:00", [final_bundle]
        )
        report = build_round_bundle(session, settlement)
        self.assertTrue(report["trades"])
        for trade in report["trades"]:
            self.assertEqual(trade["quote_observation"]["quote_notional_usd"], 35.0)
            self.assertEqual(trade["execution_price_basis"],
                             "MODELED_AGGREGATED_ROUTE_REFERENCE")
            self.assertFalse(trade["quote_notional_matches_trade"])

    def test_refuses_export_before_settlement(self):
        accounts = new_round_accounts([b.bot_id for b in BOT_CATALOG], "R2a")
        session = Arena50RoundSession("R2a", START, accounts)
        with self.assertRaisesRegex(ValueError, "fully settled"):
            build_round_bundle(session, self.settlement)


if __name__ == "__main__":
    unittest.main()

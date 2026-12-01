import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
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
        self.session.process_tick(START, [bundle()])
        self.settlement = self.session.settle("2026-12-02T01:00:00+00:00", [])

    def test_report_contains_50_independent_100_dollar_accounts_and_audit(self):
        report = build_round_bundle(self.session, self.settlement)
        self.assertEqual(len(report["bot_results"]), 50)
        self.assertTrue(all(row["summary"]["starting_cash_usd"] == 100.0
                            for row in report["bot_results"]))
        self.assertEqual(report["ledger"]["integrity"], "PASS")
        self.assertEqual(report["ledger"]["event_count"], len(self.session.ledger.events))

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

    def test_refuses_export_before_settlement(self):
        accounts = new_round_accounts([b.bot_id for b in BOT_CATALOG], "R2a")
        session = Arena50RoundSession("R2a", START, accounts)
        with self.assertRaisesRegex(ValueError, "fully settled"):
            build_round_bundle(session, self.settlement)


if __name__ == "__main__":
    unittest.main()

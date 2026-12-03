import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

from arena100.quote_validation import ExecutableQuote
from arena100.strategies import MarketSnapshot
from arena50.catalog import BOT_CATALOG
from arena50.checkpoint import load_checkpoint, save_checkpoint
from arena50.paper import new_round_accounts
from arena50.round_runner import Arena50RoundSession

START = "2026-12-02T00:00:00+00:00"
EPOCH = int(datetime.fromisoformat(START).timestamp())
MARKET_ID = "1inch-route:ethereum:base:usdc"


def bundle(timestamp=EPOCH):
    quote = ExecutableQuote(
        market_id=MARKET_ID, chain_id="ethereum",
        base_address="base", quote_address="usdc",
        base_symbol="TOKEN", quote_symbol="USDC",
        bid_price=100.0, ask_price=100.03, notional_usd=100.0,
        observed_at_seconds=timestamp, provider="test",
    )
    snapshot = MarketSnapshot(
        close=100.0, ema_fast=90.0, ema_slow=100.0, ema_long=110.0,
        rsi=95.0, volume_ratio=.1, adx=5.0, atr_pct=1.0,
        macd_hist=-.5, breakout_pct=0.0, vwap_gap_pct=-1.0,
        momentum_15m=-.5, momentum_1h=-.5, momentum_4h=-.5,
        bb_percent_b=1.0, range_position=.1, trend_strength=5.0,
        spread_pct=quote.spread_pct,
    )
    return SimpleNamespace(
        symbol="TOKEN/USDC", quote=quote, snapshot=snapshot,
        quote_market_id=quote.market_id,
    )


class Arena50CheckpointTests(unittest.TestCase):
    def make_session(self):
        accounts = new_round_accounts([b.bot_id for b in BOT_CATALOG], "R2a")
        return Arena50RoundSession("R2a", START, accounts)

    def test_roundtrip_checkpoint_restores_accounts_ledger_and_tick_clock(self):
        session = self.make_session()
        session.process_tick(START, [bundle()])
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "R2a.checkpoint.json"
            save_checkpoint(session, path)
            restored = load_checkpoint(path)
            self.assertEqual(restored.round_id, "R2a")
            self.assertEqual(restored.tick_count, 1)
            self.assertEqual(restored.last_tick, session.last_tick)
            self.assertEqual(restored.ledger.to_jsonl(), session.ledger.to_jsonl())
            self.assertEqual(set(restored.accounts), set(session.accounts))
            for bot_id in session.accounts:
                self.assertEqual(restored.accounts[bot_id].summary(),
                                 session.accounts[bot_id].summary())
            restored.process_tick(
                "2026-12-02T00:00:20+00:00",
                [bundle(EPOCH + 20)],
            )
            self.assertEqual(restored.tick_count, 2)

    def test_roundtrip_preserves_verified_seed_identity(self):
        session = self.make_session()
        session.seed_identity = {
            "source_round": "R1g",
            "source_artifact": "original R1g report",
            "ranking_sha256": "a" * 64,
            "source_file": "data/arena50/seeding/r1g-seeds.json",
            "source_file_sha256": "b" * 64,
            "seeded_bot_ids": [spec.bot_id for spec in BOT_CATALOG],
        }
        import hashlib
        canonical = json.dumps(
            [{"rank": rank, "bot_id": bot_id} for rank, bot_id in enumerate(session.seed_identity["seeded_bot_ids"], 1)],
            sort_keys=True, separators=(",", ":"), ensure_ascii=False,
        )
        session.seed_identity["ranking_sha256"] = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        session.process_tick(START, [bundle()])
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "checkpoint.json"
            save_checkpoint(session, path)
            restored = load_checkpoint(path)
        self.assertEqual(restored.seed_identity, session.seed_identity)

    def test_rejects_malformed_seed_identity_even_with_recomputed_checkpoint_hash(self):
        session = self.make_session()
        session.process_tick(START, [bundle()])
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "checkpoint.json"
            save_checkpoint(session, path)
            envelope = json.loads(path.read_text())
            envelope["payload"]["seed_identity"] = {"source_round": "R2a"}
            import hashlib
            canonical = json.dumps(envelope["payload"], sort_keys=True,
                                   separators=(",", ":"), allow_nan=False)
            envelope["sha256"] = hashlib.sha256(canonical.encode()).hexdigest()
            path.write_text(json.dumps(envelope))
            with self.assertRaisesRegex(ValueError, "seed identity is malformed"):
                load_checkpoint(path)

    def test_rejects_modified_checkpoint_payload(self):
        session = self.make_session()
        session.process_tick(START, [bundle()])
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "checkpoint.json"
            save_checkpoint(session, path)
            envelope = json.loads(path.read_text())
            envelope["payload"]["tick_count"] = 99
            path.write_text(json.dumps(envelope))
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                load_checkpoint(path)

    def test_rejects_negative_cash_even_when_outer_hash_is_recomputed(self):
        session = self.make_session()
        session.process_tick(START, [bundle()])
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "checkpoint.json"
            save_checkpoint(session, path)
            envelope = json.loads(path.read_text())
            first_bot = next(iter(envelope["payload"]["accounts"]))
            envelope["payload"]["accounts"][first_bot]["cash"] = -1.0
            import hashlib
            canonical = json.dumps(envelope["payload"], sort_keys=True,
                                   separators=(",", ":"), allow_nan=False)
            envelope["sha256"] = hashlib.sha256(canonical.encode()).hexdigest()
            path.write_text(json.dumps(envelope))
            with self.assertRaisesRegex(ValueError, "cash cannot be negative"):
                load_checkpoint(path)

    def test_rejects_account_trade_history_missing_from_ledger(self):
        session = self.make_session()
        session.process_tick(START, [bundle()])
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "checkpoint.json"
            save_checkpoint(session, path)
            envelope = json.loads(path.read_text())
            bot_id = next(iter(envelope["payload"]["accounts"]))
            account = envelope["payload"]["accounts"][bot_id]
            common = {
                "symbol": "TOKEN/USDC", "timestamp": START, "price": 100.0,
                "quantity": 0.1, "gross_usd": 10.0, "fee_usd": 0.05,
                "network_fee_usd": 0.0, "reason": "TEST",
                "realized_pnl_usd": None,
            }
            account["trades"] = [
                {"trade_id": 1, "side": "BUY", **common},
                {"trade_id": 2, "side": "SELL", **{**common, "realized_pnl_usd": -0.2}},
            ]
            account["completed_round_trips"] = 1
            import hashlib
            canonical = json.dumps(envelope["payload"], sort_keys=True,
                                   separators=(",", ":"), allow_nan=False)
            envelope["sha256"] = hashlib.sha256(canonical.encode()).hexdigest()
            path.write_text(json.dumps(envelope))
            with self.assertRaisesRegex(ValueError, "account trades do not match"):
                load_checkpoint(path)

    def test_rejects_checkpoint_with_tampered_event_chain(self):
        session = self.make_session()
        session.process_tick(START, [bundle()])
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "checkpoint.json"
            save_checkpoint(session, path)
            envelope = json.loads(path.read_text())
            envelope["payload"]["ledger_events"][0]["payload"]["symbols"] = ["FAKE/USDC"]
            import hashlib
            canonical = json.dumps(envelope["payload"], sort_keys=True,
                                   separators=(",", ":"), allow_nan=False)
            envelope["sha256"] = hashlib.sha256(canonical.encode()).hexdigest()
            path.write_text(json.dumps(envelope))
            with self.assertRaisesRegex(ValueError, "ledger integrity"):
                load_checkpoint(path)

    def test_cannot_checkpoint_before_first_tick_or_after_settlement(self):
        session = self.make_session()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "checkpoint.json"
            with self.assertRaisesRegex(ValueError, "at least one"):
                save_checkpoint(session, path)
            session.settle("2026-12-02T01:00:00+00:00", [])
            with self.assertRaisesRegex(ValueError, "settled"):
                save_checkpoint(session, path)


if __name__ == "__main__":
    unittest.main()

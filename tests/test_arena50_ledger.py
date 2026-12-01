import json
import unittest

from arena50.ledger import RoundLedger


class Arena50LedgerTests(unittest.TestCase):
    def test_hash_chained_events_verify(self):
        ledger = RoundLedger("R2a")
        ledger.append("MARKET_TICK", "2026-12-02T00:00:00+00:00",
                      {"symbols": ["TOKEN/USDC"], "count": 50})
        ledger.append("PAPER_TRADE", "2026-12-02T00:00:20+00:00",
                      {"bot_id": "BOT-001", "side": "BUY", "price": 1.0})
        valid, message = RoundLedger.verify_jsonl(ledger.to_jsonl())
        self.assertTrue(valid, message)
        self.assertIn("2 chained events", message)

    def test_detects_payload_tampering(self):
        ledger = RoundLedger("R2a")
        ledger.append("PAPER_TRADE", "2026-12-02T00:00:00+00:00",
                      {"bot_id": "BOT-001", "side": "BUY"})
        event = json.loads(ledger.to_jsonl())
        event["payload"]["side"] = "SELL"
        tampered = json.dumps(event, separators=(",", ":")) + "\n"
        valid, message = RoundLedger.verify_jsonl(tampered)
        self.assertFalse(valid)
        self.assertIn("hash mismatch", message)

    def test_detects_removed_or_reordered_event(self):
        ledger = RoundLedger("R2a")
        ledger.append("A", "2026-12-02T00:00:00+00:00", {})
        ledger.append("B", "2026-12-02T00:00:20+00:00", {})
        lines = ledger.to_jsonl().splitlines()
        valid, message = RoundLedger.verify_jsonl(lines[1] + "\n" + lines[0] + "\n")
        self.assertFalse(valid)
        self.assertIn("Sequence mismatch", message)

    def test_rejects_naive_timestamps(self):
        ledger = RoundLedger("R2a")
        with self.assertRaisesRegex(ValueError, "timezone"):
            ledger.append("A", "2026-12-02T00:00:00", {})


if __name__ == "__main__":
    unittest.main()

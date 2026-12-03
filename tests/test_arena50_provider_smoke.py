import json
import tempfile
import unittest
from types import SimpleNamespace
from pathlib import Path

from scripts.arena50_provider_smoke import (
    annotate_market_selection_with_entry_snapshot,
    write_audit_report,
)


class ProviderSmokeAuditOutputTests(unittest.TestCase):
    def test_audit_report_is_valid_json_with_normal_trailing_newline(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "nested" / "live-preflight.json"
            expected = {"status": "PASS", "entry_readiness": {"eligible": 3}}

            write_audit_report(expected, path)

            raw = path.read_bytes()
            self.assertTrue(raw.endswith(b"\n"))
            self.assertFalse(raw.endswith(b"\\n"))
            self.assertEqual(json.loads(raw.decode("utf-8")), expected)

    def test_candidate_quote_is_not_reported_as_entry_snapshot_eligibility(self):
        selection = {
            "selected_spread_pct": 0.0313,
            "selected_spread_eligible_bots": 50,
        }
        entry = SimpleNamespace(quote_spread_pct=0.8354, spread_eligible_bots=0)

        result = annotate_market_selection_with_entry_snapshot(selection, entry)

        self.assertEqual(result["candidate_selection_spread_pct"], 0.0313)
        self.assertEqual(result["candidate_selection_spread_eligible_bots"], 50)
        self.assertEqual(result["entry_snapshot_spread_pct"], 0.8354)
        self.assertEqual(result["entry_snapshot_spread_eligible_bots"], 0)
        self.assertFalse(result["entry_snapshot_quote_matches_candidate_quote"])
        self.assertIn("not the fresh quote", result["candidate_quote_role"])


if __name__ == "__main__":
    unittest.main()

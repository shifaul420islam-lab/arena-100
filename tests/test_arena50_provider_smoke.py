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

    def test_discovery_coverage_reports_quote_and_provider_filter_funnel(self):
        from scripts.arena50_provider_smoke import build_discovery_coverage_diagnostics

        observations = [
            SimpleNamespace(chain_id="base", base_symbol="TOKEN", quote_symbol="USDC"),
            SimpleNamespace(chain_id="linea", base_symbol="TOKEN2", quote_symbol="WETH"),
            SimpleNamespace(chain_id="unknown-chain", base_symbol="TOKEN3", quote_symbol="USDC"),
            SimpleNamespace(chain_id="base", base_symbol="USDT", quote_symbol="USDC"),
        ]

        result = build_discovery_coverage_diagnostics(observations)

        self.assertEqual(result["eligible_observation_count"], 4)
        self.assertEqual(result["quote_symbol_counts_before_provider_filter"], {"USDC": 3, "WETH": 1})
        self.assertEqual(result["stable_base_pairs_excluded"], 1)
        self.assertEqual(result["gecko_supported_non_stable_pairs"], 2)
        self.assertEqual(result["both_provider_supported_non_stable_pairs"], 2)
        self.assertEqual(result["both_provider_supported_usdc_pairs"], 1)
        self.assertEqual(result["unsupported_gecko_chain_counts"], {"unknown-chain": 1})

    def test_notional_spread_diagnostic_reports_cost_and_keeps_ceiling_gate(self):
        from scripts.arena50_provider_smoke import build_notional_spread_diagnostics

        class Quote:
            def __init__(self, notional):
                self.ask_price = 10.0
                self.bid_price = 9.95 if notional <= 10 else 9.90
                self.spread_pct = (self.ask_price - self.bid_price) / 9.975 * 100

        calls = []
        def quote_callable(pair, now_seconds, notional):
            calls.append((pair, now_seconds, notional))
            return Quote(notional)

        pair = SimpleNamespace(
            chain_id="base", base_symbol="TOKEN", quote_symbol="WETH",
            pair_address="pool-1",
        )
        result = build_notional_spread_diagnostics(
            quote_callable, [pair], 123, (5.0, 10.0, 40.0)
        )

        rows = result["markets"][0]["rows"]
        self.assertEqual([row["notional_usd"] for row in rows], [5.0, 10.0, 40.0])
        self.assertEqual([call[2] for call in calls], [5.0, 10.0, 40.0])
        self.assertAlmostEqual(rows[0]["same_quantity_round_trip_proceeds_usd"], 4.975)
        self.assertEqual(result["markets_tested"], 1)
        self.assertFalse(result["network_gas_included"])
        self.assertIn("does not change", result["purpose"])

    def test_fresh_candidate_scan_requotes_all_candidates_and_reports_gate_count(self):
        from scripts.arena50_provider_smoke import build_fresh_candidate_quote_diagnostics

        class Quote:
            def __init__(self, spread, observed):
                self.spread_pct = spread
                self.observed_at_seconds = observed
                self.notional_usd = 40.0

        pairs = [
            SimpleNamespace(chain_id="base", base_symbol="A", pair_address="p1"),
            SimpleNamespace(chain_id="ethereum", base_symbol="B", pair_address="p2"),
        ]
        calls = []
        def quote_callable(pair, now, notional):
            calls.append((pair.pair_address, now, notional))
            return Quote(0.20 if pair.pair_address == "p1" else 0.50, 456)

        result = build_fresh_candidate_quote_diagnostics(quote_callable, pairs, 123)

        self.assertEqual([call[0] for call in calls], ["p1", "p2"])
        self.assertEqual(result["candidate_count"], 2)
        self.assertEqual(result["markets_at_or_below_0_29_pct"], 1)
        self.assertEqual(result["best_market"]["pair_address"], "p1")
        self.assertEqual(result["best_market"]["observed_at_seconds"], 456)

    def test_fresh_candidate_scan_does_not_hide_provider_rate_limits(self):
        from arena100.oneinch_quotes import OneInchQuoteError
        from scripts.arena50_provider_smoke import build_fresh_candidate_quote_diagnostics

        pair = SimpleNamespace(chain_id="base", base_symbol="A", pair_address="p1")
        def quote_callable(*args):
            raise OneInchQuoteError("1inch HTTP 429")

        with self.assertRaisesRegex(OneInchQuoteError, "HTTP 429"):
            build_fresh_candidate_quote_diagnostics(quote_callable, [pair], 123)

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


    def test_route_complexity_diagnostic_records_invalid_quote_and_continues(self):
        from arena100.oneinch_quotes import OneInchQuoteError
        from scripts.arena50_provider_smoke import build_route_complexity_diagnostics

        class Quote:
            bid_price = 9.9
            ask_price = 10.0
            spread_pct = 1.005
            route_diagnostics = {}

        calls = []
        def quote_callable(pair, now_seconds, notional, options):
            level = options["complexityLevel"]
            calls.append(level)
            if level == 2:
                raise OneInchQuoteError("Ask cannot be below bid")
            return Quote()

        pair = SimpleNamespace(
            chain_id="base", base_symbol="TOKEN", pair_address="pool-1"
        )
        result = build_route_complexity_diagnostics(
            quote_callable, [pair], 123, levels=(1, 2, 3)
        )

        market = result["markets"][0]
        self.assertEqual(calls, [1, 2, 3])
        self.assertEqual(result["status"], "PARTIAL")
        self.assertEqual(market["invalid_quote_count"], 1)
        self.assertEqual(market["valid_quote_count"], 2)
        self.assertEqual(market["best_complexity_level"], 1)
        self.assertEqual(market["rows"][1]["quote_status"], "INVALID")

    def test_route_complexity_diagnostic_handles_all_invalid_quotes(self):
        from arena100.oneinch_quotes import OneInchQuoteError
        from scripts.arena50_provider_smoke import build_route_complexity_diagnostics

        def quote_callable(pair, now_seconds, notional, options):
            raise OneInchQuoteError("invalid two-sided quote")

        pair = SimpleNamespace(
            chain_id="base", base_symbol="TOKEN", pair_address="pool-1"
        )
        result = build_route_complexity_diagnostics(
            quote_callable, [pair], 123, levels=(1, 2)
        )

        market = result["markets"][0]
        self.assertEqual(result["status"], "PARTIAL")
        self.assertEqual(market["valid_quote_count"], 0)
        self.assertIsNone(market["best_spread_pct"])
        self.assertIsNone(result["best_market"])


if __name__ == "__main__":
    unittest.main()

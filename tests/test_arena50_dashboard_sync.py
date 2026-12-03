import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from arena50.dashboard_sync import merge_dashboard, load_round_reports, OFFICIAL_SCOPE
from arena50.ledger import RoundLedger
from arena50.bracket import build_opening_round_bracket, resolve_opening_round
from arena50.scoring import CompetitorResult


def make_latest():
    ids = [f"A50-{i + 1:02d}" for i in range(50)]
    return {
        "official_scope": list(OFFICIAL_SCOPE),
        "scope": list(OFFICIAL_SCOPE),
        "summary": {"entrants": 50, "completed_matches": 0},
        "rounds": [{"id": r, "matches": 1 if r == "R7b" else 2} for r in OFFICIAL_SCOPE[1:]],
        "bots": [{"bot_id": bot_id, "starting_balance": 100, "current_equity": 100,
                  "net_pnl": 0, "trades": 0, "status": "WAITING"} for bot_id in ids],
        "trades": [],
    }


def make_bundle(round_id, pnl=2.5):
    ledger = RoundLedger(round_id)
    stamp = "2026-12-01T00:10:00+00:00"
    quote = {"symbol": "ETH/USDC", "market_id": "pool-1", "provider": "1inch-test",
             "quote_notional_usd": 40.0, "bid_price": 100.0, "ask_price": 100.1,
             "observed_at_seconds": 1764547800, "price_basis": "AGGREGATED_ROUTE_REFERENCE"}
    ledger.append("MARKET_TICK", stamp, {"symbols": ["ETH/USDC"], "quote_observations": [quote]})
    paper_trade = {"bot_id": "A50-01", "trade_id": 1, "timestamp": stamp,
                   "symbol": "ETH/USDC", "side": "BUY", "price": 100.1,
                   "quantity": 0.5, "gross_usd": 50.05, "fee_usd": 0.25025,
                   "network_fee_usd": 0.0, "realized_pnl_usd": 0.0, "reason": "test"}
    ledger.append("PAPER_TRADE", stamp, paper_trade)
    ledger.append("ROUND_SETTLEMENT", "2026-12-01T01:00:00+00:00",
                  {"final_quote_observations": []})
    seeded_ids = [f"A50-{i + 1:02d}" for i in range(50)]
    canonical = json.dumps(
        [{"rank": rank, "bot_id": bot_id} for rank, bot_id in enumerate(seeded_ids, 1)],
        sort_keys=True, separators=(",", ":"), ensure_ascii=False,
    )
    bundle = {
        "schema_version": 1, "round_id": round_id,
        "seed_identity": {
            "source_round": "R1g", "source_artifact": "R1g official ranking report",
            "ranking_sha256": hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
            "source_file": "data/arena50/seeding/r1g-seeds.json",
            "source_file_sha256": "a" * 64, "seeded_bot_ids": seeded_ids,
        },
        "settled_at_utc": f"2026-12-01T{len(round_id):02d}:00:00+00:00",
        "tick_count": 180,
        "execution_model": {"type": "MODELED_AGGREGATED_ROUTE_REFERENCE",
                            "quote_is_exact_for_each_bot_order": False,
                            "quote_is_from_dexscreener_pool": False},
        "ledger": {"integrity": "PASS", "events": ledger.events,
                   "event_count": len(ledger.events),
                   "final_hash": ledger.events[-1]["event_hash"]},
        "bot_results": [
            {"bot_id": f"A50-{i + 1:02d}", "seed": i + 1, "round_pnl_usd": pnl,
             "qualified": True, "qualification_reasons": [],
             "summary": {"starting_cash_usd": 100, "equity_usd": 100 + pnl,
                         "round_pnl_usd": pnl, "realized_pnl_usd": pnl,
                         "completed_round_trips": 1, "dollar_minutes": 1200,
                         "cumulative_buys_usd": 55, "fees_paid_usd": .5,
                         "network_fees_paid_usd": 0, "trade_count": 2}}
            for i in range(50)
        ],
        "trades": [{"round_id": round_id, "timestamp_utc": stamp,
                    "bot_id": "A50-01", "trade_id": 1, "side": "BUY",
                    "symbol": "ETH/USDC", "price": 100.1, "quantity": 0.5,
                    "notional": 50.05, "fee": 0.25025, "network_fee": 0.0,
                    "realized_pnl": 0.0, "reason": "test",
                    "quote_observation": dict(quote),
                    "execution_price_basis": "MODELED_AGGREGATED_ROUTE_REFERENCE",
                    "quote_notional_matches_trade": False}],
    }
    if round_id == "R2a":
        bracket = build_opening_round_bracket(seeded_ids)
        results = {
            row["bot_id"]: CompetitorResult(
                bot_id=row["bot_id"], seed=row["seed"], pnl_usd=row["round_pnl_usd"],
                qualified=row["qualified"],
                completed_round_trips=row["summary"]["completed_round_trips"],
            )
            for row in bundle["bot_results"]
        }
        bundle["bracket_resolution"] = {
            "bracket": bracket,
            "resolution": resolve_opening_round(bracket, results),
        }
    return bundle


class DashboardSyncTests(unittest.TestCase):
    def test_cumulative_pnl_adds_independent_rounds_not_equity(self):
        latest = merge_dashboard(make_latest(), {
            "R2a": make_bundle("R2a", 2.5),
            "R3a": make_bundle("R3a", -1.0),
        })
        bot = latest["bots"][0]
        self.assertEqual(bot["round_pnl_total"], 1.5)
        self.assertEqual(bot["current_equity"], 99.0)
        self.assertEqual(bot["starting_balance"], 100)
        self.assertEqual(bot["completed_rounds"], 2)
        self.assertEqual(bot["trades"], 4)
        self.assertAlmostEqual(bot["return_pct"], 0.75)
        self.assertEqual(latest["summary"]["completed_rounds"], 2)
        self.assertEqual(latest["rounds"][0]["status"], "COMPLETED")


    def test_merge_publishes_verified_opening_bracket_match_and_bye_outcomes(self):
        bundle = make_bundle("R2a")
        # The fixture's bracket is independently recomputed from its settled results.
        latest = merge_dashboard(make_latest(), {"R2a": bundle})
        self.assertEqual(latest["rounds"][0]["matchups"][0]["winner"], "A50-15")
        self.assertEqual(latest["rounds"][0]["bye_outcomes"][0]["bot_id"], "A50-01")
        self.assertEqual(latest["bracket_resolution"]["resolution"]["advancing_count"], 32)

    def test_merge_rejects_fabricated_r2a_bracket_winner(self):
        bundle = make_bundle("R2a")
        bundle["bracket_resolution"]["resolution"]["match_outcomes"][0]["winner_id"] = "A50-50"
        with self.assertRaisesRegex(ValueError, "do not match the verified seeds"):
            merge_dashboard(make_latest(), {"R2a": bundle})

    def test_merge_rejects_seed_order_fingerprint_mismatch(self):
        bundle = make_bundle("R2a")
        bundle["seed_identity"]["seeded_bot_ids"].reverse()
        with self.assertRaisesRegex(ValueError, "fingerprint does not match"):
            merge_dashboard(make_latest(), {"R2a": bundle})

    def test_merge_rejects_missing_seed_identity(self):
        bundle = make_bundle("R2a")
        bundle.pop("seed_identity")
        with self.assertRaisesRegex(ValueError, "seed identity is missing"):
            merge_dashboard(make_latest(), {"R2a": bundle})

    def test_merge_rejects_trade_price_changed_outside_ledger(self):
        bundle = make_bundle("R2a")
        bundle["trades"][0]["price"] = 999.0
        with self.assertRaisesRegex(ValueError, "differs from ledger"):
            merge_dashboard(make_latest(), {"R2a": bundle})

    def test_merge_rejects_modified_quote_provenance(self):
        bundle = make_bundle("R2a")
        bundle["trades"][0]["quote_observation"]["quote_notional_usd"] = 500.0
        with self.assertRaisesRegex(ValueError, "quote provenance differs"):
            merge_dashboard(make_latest(), {"R2a": bundle})

    def test_empty_reports_do_not_create_results(self):
        latest = merge_dashboard(make_latest(), {})
        self.assertEqual(latest["status"], "NOT_STARTED")
        self.assertEqual(latest["trades"], [])
        self.assertEqual(latest["bots"][0]["round_pnl_total"], 0)

    def test_later_round_cannot_skip_an_earlier_round(self):
        with self.assertRaisesRegex(ValueError, "before all earlier rounds"):
            merge_dashboard(make_latest(), {"R3a": make_bundle("R3a")})

    def test_wrong_bot_catalog_is_rejected(self):
        bundle = make_bundle("R2a")
        bundle["bot_results"][0]["bot_id"] = "UnknownBot"
        with self.assertRaises(ValueError):
            merge_dashboard(make_latest(), {"R2a": bundle})

    def test_non_pass_ledger_is_rejected(self):
        bundle = make_bundle("R2a")
        bundle["ledger"]["integrity"] = "FAIL"
        with self.assertRaises(ValueError):
            merge_dashboard(make_latest(), {"R2a": bundle})

    def test_load_reports_rejects_tampered_exported_ledger(self):
        with tempfile.TemporaryDirectory() as tmp:
            bundle = make_bundle("R2a")
            Path(tmp, "R2a.json").write_text(json.dumps(bundle))
            Path(tmp, "R2a-ledger.jsonl").write_text('{"tampered":true}\\n')
            with self.assertRaises(ValueError):
                load_round_reports(tmp)

    def test_load_reports_requires_matching_verified_ledger_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "R2a.json").write_text(json.dumps(make_bundle("R2a")))
            with self.assertRaises(ValueError):
                load_round_reports(tmp)

    def test_load_reports_rejects_tampered_exported_ledger(self):
        with tempfile.TemporaryDirectory() as tmp:
            bundle = make_bundle("R2a")
            Path(tmp, "R2a.json").write_text(json.dumps(bundle))
            Path(tmp, "R2a-ledger.jsonl").write_text('{"tampered":true}\\n')
            with self.assertRaises(ValueError):
                load_round_reports(tmp)

    def test_load_reports_requires_matching_verified_ledger_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "R2a.json").write_text(json.dumps(make_bundle("R2a")))
            with self.assertRaises(ValueError):
                load_round_reports(tmp)

    def test_load_reports_requires_exactly_50_unique_results(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = make_bundle("R2a")
            bad["bot_results"].pop()
            Path(tmp, "R2a.json").write_text(json.dumps(bad))
            ledger = RoundLedger("R2a")
            ledger.append("ROUND_SETTLED", "2026-12-01T12:00:00+00:00", {"round_id": "R2a"})
            Path(tmp, "R2a-ledger.jsonl").write_text(ledger.to_jsonl())
            with self.assertRaises(ValueError):
                load_round_reports(tmp)


if __name__ == "__main__":
    unittest.main()

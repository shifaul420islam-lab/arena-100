import json
import tempfile
import unittest
from pathlib import Path

from arena50.catalog import BOT_CATALOG
from arena50.r1g_audit import RANKING_METHOD, verify_r1g_artifacts
from arena50.r1g_ranking import build_r1g_seed_payload


def fixture_artifacts(directory: Path):
    rows = []
    for index, spec in enumerate(BOT_CATALOG):
        rows.append({
            "bot_id": spec.bot_id,
            "round_pnl_usd": float(50 - index),
            "qualified": index < 30,
            "summary": {
                "completed_round_trips": 1 if index < 30 else 0,
                "cumulative_buys_usd": 55.0 if index < 30 else 0.0,
                "dollar_minutes": 1200.0 if index < 30 else 0.0,
            },
        })
    report = {
        "schema_version": 1,
        "round_id": "R1g",
        "tick_count": 180,
        "bot_results": rows,
        "ledger": {
            "integrity": "PASS",
            "event_count": 1,
            "final_hash": "abc123",
            "events": [{"event_hash": "abc123"}],
        },
    }
    # Mirror the production ranking ordering from the actual result rows.
    ordered = sorted(rows, key=lambda row: (
        not row["qualified"], -row["round_pnl_usd"],
        -row["summary"]["completed_round_trips"],
        -row["summary"]["cumulative_buys_usd"],
        -row["summary"]["dollar_minutes"], row["bot_id"],
    ))
    seeds = {
        "source_round": "R1g",
        "source_artifact": "R1g.json",
        "ranking_method": RANKING_METHOD,
        "rankings": [
            {"rank": rank, "bot_id": row["bot_id"]}
            for rank, row in enumerate(ordered, 1)
        ],
    }
    report_path = directory / "R1g.json"
    seeds_path = directory / "r1g-seeds.json"
    report_path.write_text(json.dumps(report), encoding="utf-8")
    seeds_path.write_text(json.dumps(seeds), encoding="utf-8")
    return report_path, seeds_path


class Arena50R1gAuditTests(unittest.TestCase):
    def test_verifies_seed_order_against_all_fifty_settlement_rows(self):
        with tempfile.TemporaryDirectory() as tmp:
            report, seeds = fixture_artifacts(Path(tmp))
            result = verify_r1g_artifacts(report, seeds)
        self.assertEqual(result["status"], "VERIFIED")
        self.assertEqual(result["bot_count"], 50)
        self.assertEqual(result["qualified_bots"], 30)
        self.assertEqual(result["seed_count"], 50)

    def test_rejects_a_seed_rank_that_does_not_match_settlement(self):
        with tempfile.TemporaryDirectory() as tmp:
            report, seeds = fixture_artifacts(Path(tmp))
            payload = json.loads(seeds.read_text())
            payload["rankings"][0], payload["rankings"][1] = payload["rankings"][1], payload["rankings"][0]
            payload["rankings"][0]["rank"], payload["rankings"][1]["rank"] = 1, 2
            seeds.write_text(json.dumps(payload))
            with self.assertRaisesRegex(ValueError, "mismatch at rank 1"):
                verify_r1g_artifacts(report, seeds)

    def test_rejects_non_r1g_or_incomplete_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            report, seeds = fixture_artifacts(Path(tmp))
            payload = json.loads(report.read_text())
            payload["round_id"] = "R2a"
            report.write_text(json.dumps(payload))
            with self.assertRaisesRegex(ValueError, "round_id"):
                verify_r1g_artifacts(report, seeds)

    def test_rejects_report_without_qualified_competitors(self):
        with tempfile.TemporaryDirectory() as tmp:
            report, seeds = fixture_artifacts(Path(tmp))
            payload = json.loads(report.read_text())
            for row in payload["bot_results"]:
                row["qualified"] = False
            report.write_text(json.dumps(payload))
            with self.assertRaisesRegex(ValueError, "no qualified competitors"):
                verify_r1g_artifacts(report, seeds)


if __name__ == "__main__":
    unittest.main()

import json
import tempfile
import unittest
from pathlib import Path

from arena50.dashboard_sync import merge_dashboard, load_round_reports, OFFICIAL_SCOPE
from arena50.ledger import RoundLedger
from arena50.ledger import RoundLedger


def make_latest():
    ids = [f"Bot{i:02d}" for i in range(50)]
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
    ledger.append("ROUND_SETTLED", "2026-12-01T12:00:00+00:00", {"round_id": round_id})
    return {
        "schema_version": 1, "round_id": round_id,
        "settled_at_utc": f"2026-12-01T{len(round_id):02d}:00:00+00:00",
        "tick_count": 180,
        "ledger": {"integrity": "PASS", "events": ledger.events,
                   "event_count": len(ledger.events),
                   "final_hash": ledger.events[-1]["event_hash"]},
        "bot_results": [
            {"bot_id": f"Bot{i:02d}", "qualified": True, "qualification_reasons": [],
             "summary": {"starting_cash_usd": 100, "equity_usd": 100 + pnl,
                         "round_pnl_usd": pnl, "realized_pnl_usd": pnl,
                         "completed_round_trips": 1, "dollar_minutes": 1200,
                         "cumulative_buys_usd": 55, "fees_paid_usd": .5,
                         "network_fees_paid_usd": 0, "trade_count": 2}}
            for i in range(50)
        ],
        "trades": [{"round_id": round_id, "timestamp_utc": "2026-12-01T00:10:00Z",
                    "bot_id": "Bot00", "trade_id": 1, "side": "BUY"}],
    }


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

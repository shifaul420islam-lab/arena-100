import ast
import unittest
from pathlib import Path
from types import SimpleNamespace

from arena50.catalog import BOT_CATALOG
from arena50.paper import PaperAccount
from arena50.round_runner import Arena50RoundSession
from arena50.live_round import Arena50LiveRoundDriver
from arena50.r1g_ranking import build_r1g_seed_payload


class Arena50R1gRankingTests(unittest.TestCase):
    def _settlement(self):
        rows = []
        for index, spec in enumerate(BOT_CATALOG):
            rows.append(SimpleNamespace(
                bot_id=spec.bot_id,
                pnl_usd=float(index),
                qualified=index % 2 == 0,
                summary={
                    "completed_round_trips": 1,
                    "cumulative_buys_usd": 55.0,
                    "dollar_minutes": 1200.0,
                },
            ))
        return SimpleNamespace(round_id="R1g", bot_results=rows)

    def test_live_r1g_runner_imports_without_starting_network_activity(self):
        import runpy
        namespace = runpy.run_path(
            "scripts/arena50_run_r1g.py", run_name="arena50_r1g_import_test"
        )
        self.assertIn("main", namespace)


    def test_r1g_runner_uses_eight_market_preflight_limits(self):
        source = Path("scripts/arena50_run_r1g.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        driver_calls = [
            node for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "Arena50LiveRoundDriver"
        ]
        self.assertEqual(len(driver_calls), 1)
        keywords = {item.arg: item.value for item in driver_calls[0].keywords}
        self.assertEqual(ast.literal_eval(keywords["max_active_markets"]), 8)
        self.assertEqual(
            ast.literal_eval(keywords["max_candle_probe_candidates"]), 8
        )

    def test_unseeded_r1g_round_session_is_allowed_for_all_50_accounts(self):
        accounts = {
            spec.bot_id: PaperAccount(spec.bot_id, "R1g")
            for spec in BOT_CATALOG
        }
        session = Arena50RoundSession("R1g", "2026-12-03T00:00:00+00:00", accounts)
        self.assertEqual(session.round_id, "R1g")
        self.assertEqual(len(session.accounts), 50)
        self.assertIsNone(session.seed_identity)

    def test_r1g_driver_requires_explicit_ranking_authorization(self):
        accounts = {
            spec.bot_id: PaperAccount(spec.bot_id, "R1g")
            for spec in BOT_CATALOG
        }
        session = Arena50RoundSession("R1g", "2026-12-03T00:00:00+00:00", accounts)
        driver = Arena50LiveRoundDriver(
            None, None, session, r1g_ranking_run_confirmed=True
        )
        self.assertTrue(driver.r1g_ranking_run_confirmed)
        self.assertFalse(driver.official_bracket_confirmed)
        self.assertFalse(driver.paper_enabled)

    def test_r1g_ranking_authorization_cannot_be_used_for_knockout(self):
        accounts = {
            spec.bot_id: PaperAccount(spec.bot_id, "R2a")
            for spec in BOT_CATALOG
        }
        session = Arena50RoundSession("R2a", "2026-12-03T00:00:00+00:00", accounts)
        with self.assertRaisesRegex(RuntimeError, "unseeded R1g session"):
            Arena50LiveRoundDriver(
                None, None, session, r1g_ranking_run_confirmed=True
            )

    def test_session_attachment_is_blocked_without_live_spread_preflight(self):
        accounts = {
            spec.bot_id: PaperAccount(spec.bot_id, "R1g")
            for spec in BOT_CATALOG
        }
        session = Arena50RoundSession("R1g", "2026-12-03T00:00:00+00:00", accounts)
        driver = Arena50LiveRoundDriver(
            None, None, r1g_ranking_run_confirmed=True, paper_enabled=True
        )
        with self.assertRaisesRegex(RuntimeError, "live preflight passes the spread gate"):
            driver.attach_r1g_session(session)

    def test_ranks_actual_settlement_metrics_with_qualified_bots_first(self):
        payload = build_r1g_seed_payload(self._settlement(), "artifacts/R1g.json")
        self.assertEqual(len(payload["rankings"]), 50)
        self.assertEqual([row["rank"] for row in payload["rankings"]], list(range(1, 51)))
        self.assertEqual(payload["rankings"][0]["bot_id"], BOT_CATALOG[48].bot_id)
        self.assertEqual(payload["rankings"][1]["bot_id"], BOT_CATALOG[46].bot_id)

    def test_refuses_official_seeds_when_every_bot_forfeits(self):
        settlement = self._settlement()
        for row in settlement.bot_results:
            row.qualified = False
        with self.assertRaisesRegex(ValueError, "no qualified competitors"):
            build_r1g_seed_payload(settlement, "artifacts/R1g.json")

    def test_rejects_non_r1g_settlement(self):
        settlement = self._settlement()
        settlement.round_id = "R2a"
        with self.assertRaisesRegex(ValueError, "R1g settlement"):
            build_r1g_seed_payload(settlement, "artifacts/R1g.json")

    def test_rejects_incomplete_roster(self):
        settlement = self._settlement()
        settlement.bot_results.pop()
        with self.assertRaisesRegex(ValueError, "exactly the canonical 50"):
            build_r1g_seed_payload(settlement, "artifacts/R1g.json")


if __name__ == "__main__":
    unittest.main()

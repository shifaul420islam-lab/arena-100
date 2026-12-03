import unittest
from types import SimpleNamespace

from arena50.catalog import BOT_CATALOG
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

    def test_ranks_actual_settlement_metrics_with_qualified_bots_first(self):
        payload = build_r1g_seed_payload(self._settlement(), "artifacts/R1g.json")
        self.assertEqual(len(payload["rankings"]), 50)
        self.assertEqual([row["rank"] for row in payload["rankings"]], list(range(1, 51)))
        self.assertEqual(payload["rankings"][0]["bot_id"], BOT_CATALOG[48].bot_id)
        self.assertEqual(payload["rankings"][1]["bot_id"], BOT_CATALOG[46].bot_id)

    def test_rejects_non_r1g_settlement(self):
        settlement = self._settlement()
        settlement.round_id = "R2a"
        with self.assertRaisesRegex(ValueError, "only from an R1g settlement"):
            build_r1g_seed_payload(settlement, "artifacts/R1g.json")

    def test_rejects_incomplete_roster(self):
        settlement = self._settlement()
        settlement.bot_results.pop()
        with self.assertRaisesRegex(ValueError, "exactly the canonical 50"):
            build_r1g_seed_payload(settlement, "artifacts/R1g.json")


if __name__ == "__main__":
    unittest.main()

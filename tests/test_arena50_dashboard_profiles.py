import json
import unittest
from pathlib import Path

from arena50.catalog import BOT_CATALOG
from arena100.strategies import BOT_CATALOG as SOURCE_CATALOG


class Arena50DashboardProfileTests(unittest.TestCase):
    def test_published_profiles_match_the_executable_catalog(self):
        path = (
            Path(__file__).resolve().parents[1]
            / "docs"
            / "arena50"
            / "data"
            / "bot-strategies.json"
        )
        payload = json.loads(path.read_text(encoding="utf-8"))
        profiles = payload["profiles"]

        self.assertEqual(payload.get("schema_version"), 1)
        self.assertEqual(len(profiles), 50)
        self.assertEqual(len(BOT_CATALOG), 50)
        self.assertEqual(
            [row["bot_id"] for row in profiles],
            [bot.bot_id for bot in BOT_CATALOG],
        )

        for index, (row, bot) in enumerate(zip(profiles, BOT_CATALOG)):
            with self.subTest(bot_id=bot.bot_id):
                source = SOURCE_CATALOG[(index // 5) * 10 + (index % 5)]
                self.assertEqual(row["name"], bot.name)
                self.assertEqual(row["family"], bot.family)
                self.assertEqual(row["variant"], bot.variant)
                self.assertEqual(row["source_catalog_bot_id"], source.bot_id)
                self.assertEqual(row["entry_rule"], bot.entry_rule)
                self.assertEqual(row["exit_rule"], bot.exit_rule)
                self.assertEqual(row["parameters"], dict(bot.parameters))
                self.assertEqual(row["risk_per_trade_pct"], bot.risk_per_trade_pct)
                self.assertEqual(row["max_position_pct"], bot.max_position_pct)
                self.assertEqual(row["stop_atr"], bot.stop_atr)
                self.assertEqual(row["target_r"], bot.target_r)
                self.assertEqual(row["max_hold_minutes"], bot.max_hold_minutes)
                self.assertEqual(row["max_trades_per_round"], bot.max_trades_per_round)

        self.assertEqual(len({row["name"] for row in profiles}), 50)
        self.assertEqual(
            len({json.dumps(row["parameters"], sort_keys=True) for row in profiles}),
            50,
        )


if __name__ == "__main__":
    unittest.main()

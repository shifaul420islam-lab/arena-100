import json
import unittest
from pathlib import Path


class PublishedDashboardSeedingStateTests(unittest.TestCase):
    def test_missing_r1g_source_is_never_reported_as_accepted(self):
        path = Path(__file__).parents[1] / "docs" / "arena50" / "data" / "latest.json"
        dashboard = json.loads(path.read_text(encoding="utf-8"))

        seeding = dashboard["seeding"]
        r1g = next(row for row in dashboard["rounds"] if row["id"] == "R1g")

        self.assertFalse(seeding["accepted"])
        self.assertEqual(seeding["audit_gate_status"], "FAIL")
        self.assertEqual(seeding["known_competitor_count"], 50)
        self.assertEqual(seeding["unresolved_seed_slots"], 50)
        self.assertEqual(seeding["bye_seeds"], [])
        self.assertEqual(r1g["status"], "BLOCKED_MISSING_VERIFIED_RANKINGS")
        self.assertEqual(r1g["audit_gate_status"], "FAIL")
        self.assertTrue(all(bot["seed"] is None and bot["rank"] is None
                            for bot in dashboard["bots"]))


if __name__ == "__main__":
    unittest.main()

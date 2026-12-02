import unittest

from arena50.catalog import BOT_CATALOG
from arena50.seeding import validate_r1g_seed_payload


def valid_payload():
    # Synthetic fixture for validation only; never written as official seeds.
    return {
        "source_round": "R1g",
        "source_artifact": "TEST FIXTURE ONLY",
        "rankings": [
            {"rank": rank, "bot_id": spec.bot_id}
            for rank, spec in enumerate(BOT_CATALOG, start=1)
        ],
    }


class Arena50SeedingTests(unittest.TestCase):
    def test_validates_complete_ranked_catalog_and_builds_bracket(self):
        result = validate_r1g_seed_payload(valid_payload())
        self.assertEqual(result["seed_count"], 50)
        self.assertEqual(result["seeded_bot_ids"], [s.bot_id for s in BOT_CATALOG])
        self.assertEqual(result["bracket"]["bye_count"], 14)
        self.assertEqual(result["bracket"]["match_count"], 18)

    def test_ranking_fingerprint_is_stable_when_rows_are_reordered(self):
        payload = valid_payload()
        first = validate_r1g_seed_payload(payload)
        payload["rankings"].reverse()
        second = validate_r1g_seed_payload(payload)
        self.assertEqual(first["ranking_sha256"], second["ranking_sha256"])
        self.assertEqual(len(first["ranking_sha256"]), 64)

    def test_seed_file_records_exact_source_file_fingerprint(self):
        import hashlib
        import json
        import tempfile
        from pathlib import Path
        from arena50.seeding import load_r1g_seed_file

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "r1g-seeds.json"
            raw = (json.dumps(valid_payload()) + "\\n").encode("utf-8")
            path.write_bytes(raw)
            result = load_r1g_seed_file(path)
        self.assertEqual(result["source_file_sha256"], hashlib.sha256(raw).hexdigest())
        self.assertEqual(len(result["source_file_sha256"]), 64)

    def test_input_row_order_does_not_override_explicit_rank(self):
        payload = valid_payload()
        payload["rankings"].reverse()
        result = validate_r1g_seed_payload(payload)
        self.assertEqual(result["seeded_bot_ids"][0], BOT_CATALOG[0].bot_id)

    def test_rejects_wrong_source_round(self):
        payload = valid_payload()
        payload["source_round"] = "R2a"
        with self.assertRaisesRegex(ValueError, "exactly R1g"):
            validate_r1g_seed_payload(payload)

    def test_rejects_missing_source_artifact(self):
        payload = valid_payload()
        payload["source_artifact"] = " "
        with self.assertRaisesRegex(ValueError, "original R1g source"):
            validate_r1g_seed_payload(payload)

    def test_rejects_incomplete_rankings(self):
        payload = valid_payload()
        payload["rankings"].pop()
        with self.assertRaisesRegex(ValueError, "exactly 50"):
            validate_r1g_seed_payload(payload)

    def test_rejects_duplicate_rank(self):
        payload = valid_payload()
        payload["rankings"][-1]["rank"] = 49
        with self.assertRaisesRegex(ValueError, "Duplicate R1g rank"):
            validate_r1g_seed_payload(payload)

    def test_rejects_boolean_rank(self):
        payload = valid_payload()
        payload["rankings"][0]["rank"] = True
        with self.assertRaisesRegex(ValueError, "integer from 1 through 50"):
            validate_r1g_seed_payload(payload)

    def test_rejects_duplicate_bot(self):
        payload = valid_payload()
        payload["rankings"][-1]["bot_id"] = payload["rankings"][0]["bot_id"]
        with self.assertRaisesRegex(ValueError, "Duplicate R1g bot_id"):
            validate_r1g_seed_payload(payload)

    def test_rejects_unknown_or_missing_catalog_member(self):
        payload = valid_payload()
        payload["rankings"][-1]["bot_id"] = "NOT-A-CATALOG-BOT"
        with self.assertRaisesRegex(ValueError, "exact ARENA 50 catalog"):
            validate_r1g_seed_payload(payload)

    def test_rejects_missing_rank_even_if_50_rows_exist(self):
        payload = valid_payload()
        payload["rankings"][-1]["rank"] = 49
        with self.assertRaisesRegex(ValueError, "Duplicate R1g rank"):
            validate_r1g_seed_payload(payload)


    def test_loads_valid_seed_file(self):
        import json
        import tempfile
        from pathlib import Path
        from arena50.seeding import load_r1g_seed_file

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "r1g-seeds.json"
            path.write_text(json.dumps(valid_payload()), encoding="utf-8")
            result = load_r1g_seed_file(path)
        self.assertEqual(result["seed_count"], 50)
        self.assertEqual(result["source_artifact"], "TEST FIXTURE ONLY")

    def test_missing_seed_file_fails_closed(self):
        import tempfile
        from pathlib import Path
        from arena50.seeding import load_r1g_seed_file

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "missing.json"
            with self.assertRaisesRegex(ValueError, "not found"):
                load_r1g_seed_file(path)

    def test_malformed_json_seed_file_fails_closed(self):
        import tempfile
        from pathlib import Path
        from arena50.seeding import load_r1g_seed_file

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "broken.json"
            path.write_text('{"source_round": ', encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "not valid JSON"):
                load_r1g_seed_file(path)

    def test_valid_json_with_invalid_payload_fails_closed(self):
        import json
        import tempfile
        from pathlib import Path
        from arena50.seeding import load_r1g_seed_file

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "wrong-source.json"
            payload = valid_payload()
            payload["source_round"] = "R2a"
            path.write_text(json.dumps(payload), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "exactly R1g"):
                load_r1g_seed_file(path)


if __name__ == "__main__":
    unittest.main()

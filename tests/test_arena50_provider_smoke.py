import json
import tempfile
import unittest
from pathlib import Path

from scripts.arena50_provider_smoke import write_audit_report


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


if __name__ == "__main__":
    unittest.main()

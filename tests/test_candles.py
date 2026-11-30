import json
import unittest
from arena100.candles import (
    Candle, GeckoTerminalClient, gecko_network_for_dex_chain,
)

class FakeResponse:
    status = 200
    def __init__(self, payload):
        self.payload = payload
    def __enter__(self): return self
    def __exit__(self, *args): return False
    def read(self): return json.dumps(self.payload).encode()

class CandleDataTests(unittest.TestCase):
    def test_chain_mapping_is_explicit(self):
        self.assertEqual(gecko_network_for_dex_chain("ethereum"), "eth")
        self.assertEqual(gecko_network_for_dex_chain("polygon"), "polygon_pos")
        with self.assertRaises(ValueError):
            gecko_network_for_dex_chain("unknown-chain")

    def test_candle_validates_ohlc(self):
        with self.assertRaises(ValueError):
            Candle(100, 10, 8, 9, 10, 100)

    def test_fetch_normalizes_and_sorts_completed_candles(self):
        payload = {"data": {"attributes": {"ohlcv_list": [
            [1800, 10, 12, 9, 11, 100],
            [900, 9, 11, 8, 10, 90],
            [2700, 11, 13, 10, 12, 110],
        ]}}}
        client = GeckoTerminalClient(opener=lambda *a, **k: FakeResponse(payload),
                                     clock=lambda: 100.0, sleeper=lambda _: None)
        rows = client.fetch_pool_ohlcv("ethereum", "pool", "minute", 15,
                                       limit=20, now_seconds=3000)
        self.assertEqual([x.timestamp for x in rows], [900, 1800])
        self.assertEqual(rows[0].close, 10)
        self.assertEqual(client.request_count, 1)

    def test_rejects_unsupported_aggregate(self):
        client = GeckoTerminalClient()
        with self.assertRaises(ValueError):
            client.fetch_pool_ohlcv("ethereum", "pool", "minute", 10)

    def test_rejects_partial_current_candle(self):
        payload = {"data": {"attributes": {"ohlcv_list": [
            [1800, 10, 12, 9, 11, 100],
        ]}}}
        client = GeckoTerminalClient(opener=lambda *a, **k: FakeResponse(payload),
                                     clock=lambda: 100.0, sleeper=lambda _: None)
        rows = client.fetch_pool_ohlcv("ethereum", "pool", "minute", 15,
                                       now_seconds=2000)
        self.assertEqual(rows, [])

if __name__ == "__main__":
    unittest.main()

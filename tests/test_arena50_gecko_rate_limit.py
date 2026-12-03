import json
import unittest
from urllib.error import HTTPError
from io import BytesIO

from arena50.gecko import Arena50GeckoTerminalClient, GeckoTerminalError


class FakeResponse:
    def __init__(self, status, payload=None, headers=None):
        self.status = status
        self.headers = headers or {}
        self.payload = payload or {"data": {"attributes": {"ohlcv_list": []}}}
    def __enter__(self):
        return self
    def __exit__(self, *args):
        return False
    def read(self):
        return json.dumps(self.payload).encode("utf-8")


class Arena50GeckoRateLimitTests(unittest.TestCase):
    def test_retries_http_420_response_then_succeeds(self):
        responses = [FakeResponse(420, headers={"Retry-After": "7"}), FakeResponse(200)]
        sleeps = []
        client = Arena50GeckoTerminalClient(
            opener=lambda *args, **kwargs: responses.pop(0),
            clock=lambda: 100.0,
            sleeper=sleeps.append,
            min_request_interval_seconds=6.0,
            retry_backoff_seconds=2.0,
        )
        result = client.fetch_pool_ohlcv("ethereum", "0xpool")
        self.assertEqual(result, [])
        self.assertEqual(sleeps, [7.0])
        self.assertEqual(client.request_count, 1)

    def test_retries_http_429_exception_then_succeeds(self):
        responses = [
            HTTPError("https://example.test", 429, "Too Many Requests",
                      {"Retry-After": "9"}, BytesIO(b"")),
            FakeResponse(200),
        ]
        sleeps = []
        client = Arena50GeckoTerminalClient(
            opener=lambda *args, **kwargs: responses.pop(0),
            clock=lambda: 100.0,
            sleeper=sleeps.append,
            min_request_interval_seconds=6.0,
            retry_backoff_seconds=2.0,
        )
        self.assertEqual(client.fetch_pool_ohlcv("ethereum", "0xpool"), [])
        self.assertEqual(sleeps, [9.0])
        self.assertEqual(client.request_count, 1)

    def test_stops_after_bounded_420_retries(self):
        sleeps = []
        client = Arena50GeckoTerminalClient(
            opener=lambda *args, **kwargs: FakeResponse(420),
            clock=lambda: 100.0,
            sleeper=sleeps.append,
            min_request_interval_seconds=6.0,
            max_429_retries=2,
            retry_backoff_seconds=3.0,
        )
        with self.assertRaisesRegex(GeckoTerminalError, "HTTP 420"):
            client.fetch_pool_ohlcv("ethereum", "0xpool")
        self.assertEqual(sleeps, [3.0, 6.0])
        self.assertEqual(client.request_count, 0)


if __name__ == "__main__":
    unittest.main()

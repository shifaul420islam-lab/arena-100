import unittest

from arena100.candles import Candle
from arena100.quote_validation import ExecutableQuote
from arena50.snapshot import build_arena50_snapshot


NOW = 2_000_000_000
MARKET_ID = "ethereum:0xpool"


def make_candles(count, interval, now=NOW):
    last_open = (now // interval) * interval - interval
    rows = []
    previous = 100.0
    for i in range(count):
        timestamp = last_open - (count - 1 - i) * interval
        close = 100.0 + i * 0.025 + ((i % 7) - 3) * 0.012
        high = max(previous, close) * 1.002
        low = min(previous, close) * 0.998
        rows.append(Candle(timestamp, previous, high, low, close, 10000 + i * 10))
        previous = close
    return rows


def make_quote(**changes):
    values = dict(
        market_id=MARKET_ID, chain_id="ethereum",
        base_address="0xbase", quote_address="0xquote",
        base_symbol="ABC", quote_symbol="USDC",
        bid_price=104.90, ask_price=105.10, notional_usd=100.0,
        observed_at_seconds=NOW - 5, provider="test-fixture",
    )
    values.update(changes)
    return ExecutableQuote(**values)


class Arena50SnapshotTests(unittest.TestCase):
    def candles(self):
        return (
            make_candles(240, 900),
            make_candles(30, 3600),
            make_candles(30, 14400),
        )

    def test_builds_snapshot_from_three_completed_timeframes_and_fresh_quote(self):
        c15, c1h, c4h = self.candles()
        result = build_arena50_snapshot(
            c15, c1h, c4h, make_quote(), NOW, MARKET_ID
        )
        self.assertGreater(result.close, 0)
        self.assertGreaterEqual(result.rsi, 0)
        self.assertLessEqual(result.rsi, 100)
        self.assertAlmostEqual(result.spread_pct, make_quote().spread_pct)
        self.assertGreater(result.ema_long, 0)

    def test_rejects_forming_15m_candle(self):
        c15, c1h, c4h = self.candles()
        forming = list(c15)
        last = forming[-1]
        forming[-1] = Candle(NOW - 300, last.open, last.high, last.low,
                             last.close, last.volume_usd)
        with self.assertRaisesRegex(ValueError, "not complete"):
            build_arena50_snapshot(
                forming, c1h, c4h, make_quote(), NOW, MARKET_ID
            )

    def test_rejects_quote_for_different_market(self):
        c15, c1h, c4h = self.candles()
        with self.assertRaisesRegex(ValueError, "different market"):
            build_arena50_snapshot(
                c15, c1h, c4h, make_quote(market_id="other:pool"),
                NOW, MARKET_ID
            )

    def test_rejects_stale_executable_quote(self):
        c15, c1h, c4h = self.candles()
        with self.assertRaisesRegex(ValueError, "stale"):
            build_arena50_snapshot(
                c15, c1h, c4h,
                make_quote(observed_at_seconds=NOW - 60), NOW, MARKET_ID
            )

    def test_rejects_insufficient_ema200_history(self):
        _, c1h, c4h = self.candles()
        with self.assertRaisesRegex(ValueError, "201"):
            build_arena50_snapshot(
                make_candles(200, 900), c1h, c4h,
                make_quote(), NOW, MARKET_ID
            )


if __name__ == "__main__":
    unittest.main()

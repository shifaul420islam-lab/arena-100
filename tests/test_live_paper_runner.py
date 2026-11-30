import unittest
from unittest.mock import patch

from arena100.live_paper_runner import run_live_paper_round
from arena100.round_engine import MarketTick
from arena100.strategies import MarketSnapshot


def market_snapshot():
    return MarketSnapshot(
        close=100.0, ema_fast=99.0, ema_slow=98.0, ema_long=95.0,
        rsi=55.0, volume_ratio=1.2, adx=20.0, atr_pct=0.5,
        macd_hist=0.1, breakout_pct=0.2, vwap_gap_pct=0.1,
        momentum_15m=0.2, momentum_1h=0.3, momentum_4h=0.4,
        bb_percent_b=0.6, range_position=0.7, trend_strength=20.0,
        spread_pct=0.1,
    )


class FakeClock:
    def __init__(self):
        self.wall = 1_800_000_000.0
        self.elapsed = 0.0

    def time(self):
        return self.wall

    def monotonic(self):
        return self.elapsed

    def sleep(self, seconds):
        self.elapsed += seconds
        self.wall += seconds


class LivePaperRunnerTests(unittest.TestCase):
    def test_collects_live_ticks_and_simulates_100_bots_without_official_r1g(self):
        fake = FakeClock()
        requested = []

        def builder(client, symbol, now_seconds, **kwargs):
            requested.append(kwargs["requested_notional_usd"])
            return MarketTick(
                f"binance:spot:{symbol}",
                now_seconds,
                market_snapshot(),
                99.9,
                100.1,
            )

        report = run_live_paper_round(
            object(),
            "btcusdt",
            duration_seconds=60,
            observation_seconds=20,
            clock=fake.time,
            monotonic=fake.monotonic,
            sleeper=fake.sleep,
            tick_builder=builder,
        )

        self.assertEqual(report["status"], "PASS")
        self.assertEqual(report["mode"], "PAPER-DRY-RUN")
        self.assertEqual(report["bot_count"], 100)
        self.assertEqual(report["observation_count"], 4)
        self.assertEqual(report["observed_duration_seconds"], 60)
        self.assertFalse(report["trading"])
        self.assertFalse(report["official_r1g_started"])
        self.assertEqual(len(report["results"]), 100)
        self.assertEqual(set(requested), {400.0})

    def test_rejects_duration_over_one_hour(self):
        with self.assertRaisesRegex(ValueError, "between 60 seconds and 3600"):
            run_live_paper_round(object(), duration_seconds=3601)

    def test_rejects_duplicate_or_non_increasing_quote_timestamps(self):
        fake = FakeClock()

        def repeated_builder(client, symbol, now_seconds, **kwargs):
            return MarketTick(
                f"binance:spot:{symbol}",
                1_800_000_000,
                market_snapshot(),
                99.9,
                100.1,
            )

        with self.assertRaisesRegex(ValueError, "strictly increasing"):
            run_live_paper_round(
                object(),
                "BTCUSDT",
                duration_seconds=60,
                observation_seconds=20,
                clock=fake.time,
                monotonic=fake.monotonic,
                sleeper=fake.sleep,
                tick_builder=repeated_builder,
            )


if __name__ == "__main__":
    unittest.main()

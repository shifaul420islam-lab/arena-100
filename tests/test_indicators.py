import unittest
from arena100.candles import Candle
from arena100.indicators import build_market_snapshot, _ema, _rsi

def series(count, step, start=100.0):
    rows=[]
    for i in range(count):
        close=start + i * 0.1
        rows.append(Candle(1_700_000_000+i*step, close-0.03, close+0.1,
                           close-0.1, close, 1000+i))
    return rows

class IndicatorTests(unittest.TestCase):
    def test_ema_and_rsi_are_calculated(self):
        self.assertGreater(_ema([float(i) for i in range(1, 30)], 9), 20)
        self.assertEqual(_rsi([float(i) for i in range(20)]), 100.0)

    def test_snapshot_uses_completed_multitimeframe_candles(self):
        result=build_market_snapshot(series(220,900),series(4,3600),
                                     series(4,14400),spread_pct=0.08)
        self.assertGreater(result.ema_long, 100)
        self.assertGreater(result.atr_pct, 0)
        self.assertEqual(result.spread_pct, 0.08)
        self.assertTrue(0 <= result.rsi <= 100)

    def test_missing_spread_is_not_silently_assumed(self):
        with self.assertRaises(ValueError):
            build_market_snapshot(series(220,900),series(4,3600),
                                  series(4,14400),spread_pct=float("nan"))

    def test_insufficient_history_fails_closed(self):
        with self.assertRaises(ValueError):
            build_market_snapshot(series(100,900),series(4,3600),
                                  series(4,14400),spread_pct=0.1)

if __name__ == "__main__":
    unittest.main()

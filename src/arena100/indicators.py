"""Indicator calculations from completed OHLCV candles only."""
from __future__ import annotations

import math
from collections.abc import Sequence
from .candles import Candle
from .strategies import MarketSnapshot
from .quote_validation import ExecutableQuote

def _ema(values: Sequence[float], period: int) -> float:
    if len(values) < period:
        raise ValueError(f"EMA{period} needs at least {period} observations")
    alpha = 2.0 / (period + 1)
    value = sum(values[:period]) / period
    for item in values[period:]:
        value = alpha * item + (1 - alpha) * value
    return value

def _rsi(values: Sequence[float], period: int = 14) -> float:
    if len(values) <= period:
        raise ValueError(f"RSI{period} needs at least {period + 1} closes")
    changes = [values[i] - values[i - 1] for i in range(1, len(values))]
    gains = [max(x, 0.0) for x in changes]
    losses = [max(-x, 0.0) for x in changes]
    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period
    for gain, loss in zip(gains[period:], losses[period:]):
        avg_gain = (avg_gain * (period - 1) + gain) / period
        avg_loss = (avg_loss * (period - 1) + loss) / period
    if avg_loss == 0:
        return 100.0 if avg_gain else 50.0
    rs = avg_gain / avg_loss
    return 100.0 - 100.0 / (1.0 + rs)

def _true_ranges(candles: Sequence[Candle]) -> list[float]:
    result = []
    for i, c in enumerate(candles):
        previous = candles[i - 1].close if i else c.close
        result.append(max(c.high - c.low, abs(c.high - previous), abs(c.low - previous)))
    return result

def _atr(candles: Sequence[Candle], period: int = 14) -> float:
    if len(candles) < period + 1:
        raise ValueError(f"ATR{period} needs at least {period + 1} candles")
    trs = _true_ranges(candles)
    value = sum(trs[1:period + 1]) / period
    for tr in trs[period + 1:]:
        value = (value * (period - 1) + tr) / period
    return value

def _adx(candles: Sequence[Candle], period: int = 14) -> float:
    if len(candles) < period * 2 + 1:
        raise ValueError(f"ADX{period} needs at least {period * 2 + 1} candles")
    plus_dm, minus_dm, tr = [], [], _true_ranges(candles)
    for prev, cur in zip(candles, candles[1:]):
        up, down = cur.high - prev.high, prev.low - cur.low
        plus_dm.append(up if up > down and up > 0 else 0.0)
        minus_dm.append(down if down > up and down > 0 else 0.0)
    start = period
    atr = sum(tr[1:period + 1]) / period
    p = sum(plus_dm[:period]) / period
    m = sum(minus_dm[:period]) / period
    dx_values = []
    for i in range(start, len(plus_dm)):
        if i > start:
            atr = (atr * (period - 1) + tr[i + 1]) / period
            p = (p * (period - 1) + plus_dm[i]) / period
            m = (m * (period - 1) + minus_dm[i]) / period
        denominator = p + m
        dx_values.append(100.0 * abs(p - m) / denominator if denominator else 0.0)
    if len(dx_values) < period:
        raise ValueError("Insufficient directional movement history for ADX")
    value = sum(dx_values[:period]) / period
    for dx in dx_values[period:]:
        value = (value * (period - 1) + dx) / period
    return value

def build_market_snapshot(candles_15m: Sequence[Candle],
                           candles_1h: Sequence[Candle],
                           candles_4h: Sequence[Candle],
                           quote: ExecutableQuote,
                           now_seconds: int,
                           market_id: str) -> MarketSnapshot:
    """Build one snapshot from completed candles and a matching fresh quote.

    EMA fast/slow/long are EMA9/EMA21/EMA200 on 15m closes. Momentum values
    are percentage returns over 1, 1, and 1 completed candle respectively.
    """
    if quote.market_id != market_id:
        raise ValueError("Executable quote belongs to a different market")
    spread_pct = quote.require_fresh(now_seconds)
    for label, rows in (("15m", candles_15m), ("1h", candles_1h), ("4h", candles_4h)):
        if len(rows) < 2:
            raise ValueError(f"At least two completed {label} candles are required")
        if any(rows[i].timestamp >= rows[i + 1].timestamp for i in range(len(rows) - 1)):
            raise ValueError(f"{label} candles must be strictly chronological")
    closes = [c.close for c in candles_15m]
    last = candles_15m[-1]
    if len(candles_15m) < 201:
        raise ValueError(f"15m strategy snapshot requires 201 completed candles for EMA200; received {len(candles_15m)}")
    if len(candles_15m) < 29:
        raise ValueError("Insufficient 15m history for MACD signal")
    macd_line = [_ema(closes[:i], 12) - _ema(closes[:i], 26)
                 for i in range(26, len(closes) + 1)]
    macd_signal = _ema(macd_line, 9)
    atr = _atr(candles_15m)
    adx = _adx(candles_15m)
    window = candles_15m[-20:]
    mean_volume = sum(c.volume_usd for c in candles_15m[-21:-1]) / 20
    volume_ratio = last.volume_usd / mean_volume if mean_volume > 0 else 0.0
    high20 = max(c.high for c in candles_15m[-21:-1])
    low20 = min(c.low for c in window)
    high20_window = max(c.high for c in window)
    range_width = high20_window - low20
    range_position = (last.close - low20) / range_width if range_width > 0 else 0.5
    dollar_volume = sum(c.volume_usd for c in window)
    vwap = (sum(((c.high + c.low + c.close) / 3) * c.volume_usd for c in window) /
            dollar_volume) if dollar_volume > 0 else last.close
    bb_mean = sum(closes[-20:]) / 20
    variance = sum((x - bb_mean) ** 2 for x in closes[-20:]) / 20
    bb_std = math.sqrt(variance)
    bb_percent = (last.close - (bb_mean - 2 * bb_std)) / (4 * bb_std) if bb_std else 0.5
    return MarketSnapshot(
        close=last.close,
        ema_fast=_ema(closes, 9),
        ema_slow=_ema(closes, 21),
        ema_long=_ema(closes, 200),
        rsi=_rsi(closes),
        volume_ratio=volume_ratio,
        adx=adx,
        atr_pct=atr / last.close * 100,
        macd_hist=macd_line[-1] - macd_signal,
        breakout_pct=(last.close / high20 - 1) * 100 if high20 else 0.0,
        vwap_gap_pct=(last.close / vwap - 1) * 100 if vwap else 0.0,
        momentum_15m=(last.close / candles_15m[-2].close - 1) * 100,
        momentum_1h=(candles_1h[-1].close / candles_1h[-2].close - 1) * 100,
        momentum_4h=(candles_4h[-1].close / candles_4h[-2].close - 1) * 100,
        bb_percent_b=bb_percent,
        range_position=max(0.0, min(1.0, range_position)),
        trend_strength=adx,
        spread_pct=spread_pct,
    )

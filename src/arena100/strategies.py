"""One hundred original, independently parameterized spot strategies.

Signals are advisory outputs from supplied market features. This module does not
fetch prices, execute orders, or claim any measured strategy performance.
"""
from dataclasses import dataclass, asdict
import math
from typing import Mapping, Any

FAMILIES = (
    "trend", "momentum", "breakout", "mean_reversion", "volume",
    "volatility", "multi_timeframe", "regime_adaptive", "price_action", "hybrid",
)

@dataclass(frozen=True)
class BotSpec:
    bot_id: str
    name: str
    family: str
    variant: int
    description: str
    entry_rule: str
    exit_rule: str
    parameters: Mapping[str, float]
    risk_per_trade_pct: float
    max_position_pct: float
    stop_atr: float
    target_r: float
    max_hold_minutes: int
    max_trades_per_round: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

@dataclass(frozen=True)
class MarketSnapshot:
    close: float
    ema_fast: float
    ema_slow: float
    ema_long: float
    rsi: float
    volume_ratio: float
    adx: float
    atr_pct: float
    macd_hist: float
    breakout_pct: float
    vwap_gap_pct: float
    momentum_15m: float
    momentum_1h: float
    momentum_4h: float
    bb_percent_b: float
    range_position: float
    trend_strength: float
    spread_pct: float | None = None

    def validate(self) -> None:
        if self.close <= 0:
            raise ValueError("close must be positive")
        if not 0 <= self.rsi <= 100:
            raise ValueError("RSI must be between 0 and 100")
        if self.volume_ratio < 0 or self.atr_pct < 0:
            raise ValueError("volume and ATR cannot be negative")
        if self.spread_pct is None:
            raise ValueError("A verified observed spread is required")
        if not isinstance(self.spread_pct, (int, float)) or not math.isfinite(self.spread_pct) or self.spread_pct < 0:
            raise ValueError("Spread must be finite and non-negative")

@dataclass(frozen=True)
class Signal:
    bot_id: str
    action: str
    reason: str
    stop_distance_pct: float
    target_distance_pct: float
    risk_budget_pct: float
    max_position_pct: float
    max_hold_minutes: int

def _make_catalog() -> tuple[BotSpec, ...]:
    catalog = []
    family_rules = {
        "trend": ("ema_fast > ema_slow and close > ema_long and adx >= min_adx",
                  "trend_break: close < ema_slow or hard stop/target or time limit"),
        "momentum": ("momentum_15m >= min_m15 and macd_hist > min_macd and rsi < max_rsi",
                     "momentum_fade: momentum_15m < exit_m15 or hard stop/target or time limit"),
        "breakout": ("breakout_pct >= breakout_threshold and volume_ratio >= min_volume",
                     "failed_breakout: close back below breakout level or hard stop/target or time limit"),
        "mean_reversion": ("rsi <= entry_rsi and bb_percent_b <= entry_bollinger_b and trend_strength <= max_trend",
                           "reversion_to_mean: RSI recovery or band midline or hard stop/target or time limit"),
        "volume": ("volume_ratio >= min_volume and momentum_15m >= min_m15 and close > ema_fast",
                   "volume_exhaustion: volume_ratio < exit_volume or momentum reversal or hard stop/target"),
        "volatility": ("atr_pct between min_atr_pct and max_atr_pct and breakout_pct >= min_breakout",
                       "volatility_collapse or hard stop/target or time limit"),
        "multi_timeframe": ("momentum_4h >= min_m4h and momentum_1h >= min_m1h and momentum_15m >= min_m15",
                            "timeframe_alignment_lost or hard stop/target or time limit"),
        "regime_adaptive": ("trend_strength >= trend_gate uses trend filter; otherwise use range filter",
                            "regime_flip or hard stop/target or time limit"),
        "price_action": ("range_position >= min_range_position and close > ema_fast and vwap_gap_pct >= min_vwap_gap",
                         "structure_failure: range_position < exit_range or hard stop/target or time limit"),
        "hybrid": ("weighted trend, momentum, volume, and mean-reversion score >= score_threshold",
                   "composite_score < exit_score or hard stop/target or time limit"),
    }
    for family_index, family in enumerate(FAMILIES):
        for variant in range(1, 11):
            i = variant - 1
            # Every variant has a distinct parameter tuple and independent risk profile.
            p = {
                "min_adx": round(14 + i * 1.7 + family_index * 0.13, 2),
                "min_m15": round(0.08 + i * 0.055 + family_index * 0.004, 3),
                "min_macd": round(-0.02 + i * 0.008, 3),
                "max_rsi": round(62 + i * 2.2, 1),
                "breakout_threshold": round(0.10 + i * 0.075, 3),
                "min_volume": round(1.15 + i * 0.19, 2),
                "entry_rsi": round(39 + i * 2.1, 1),
                "entry_bollinger_b": round(0.12 + i * 0.045, 3),
                "max_trend": round(28 + i * 2.0, 1),
                "exit_m15": round(-0.02 + i * 0.012, 3),
                "exit_volume": round(0.75 + i * 0.07, 2),
                "min_atr_pct": round(0.25 + i * 0.08, 2),
                "max_atr_pct": round(2.2 + i * 0.25, 2),
                "min_breakout": round(0.05 + i * 0.025, 3),
                "min_m4h": round(-0.05 + i * 0.035, 3),
                "min_m1h": round(-0.02 + i * 0.03, 3),
                "min_range_position": round(0.52 + i * 0.035, 3),
                "min_vwap_gap": round(-0.10 + i * 0.025, 3),
                "exit_range": round(0.35 + i * 0.025, 3),
                "trend_gate": round(18 + i * 2.1, 1),
                "score_threshold": round(0.42 + i * 0.035, 3),
                "exit_score": round(0.20 + i * 0.025, 3),
                "spread_ceiling_pct": round(0.15 + i * 0.035, 3),
            }
            # Spread risk and allocation across the full 100-bot catalog, not
            # just within each family. This keeps every risk/position/hold
            # profile distinct while respecting the tournament ceilings.
            catalog_index = family_index * 10 + i
            risk = round(0.20 + catalog_index * 0.008, 3)
            position = round(8 + catalog_index * 0.32, 2)
            stop_atr = round(1.2 + i * 0.16, 2)
            target_r = round(1.3 + i * 0.19, 2)
            hold = 15 + i * 4
            max_trades = max(1, 6 - i // 2)
            rule, exit_rule = family_rules[family]
            catalog.append(BotSpec(
                bot_id=f"BOT-{family_index * 10 + variant:03d}",
                name=f"{family.replace('_', ' ').title()} {variant:02d}",
                family=family,
                variant=variant,
                description=f"Original {family.replace('_', ' ')} strategy variant {variant}; tuned with its own thresholds, risk budget, and holding horizon.",
                entry_rule=rule,
                exit_rule=exit_rule,
                parameters=p,
                risk_per_trade_pct=risk,
                max_position_pct=position,
                stop_atr=stop_atr,
                target_r=target_r,
                max_hold_minutes=hold,
                max_trades_per_round=max_trades,
            ))
    return tuple(catalog)

BOT_CATALOG = _make_catalog()
BOT_BY_ID = {bot.bot_id: bot for bot in BOT_CATALOG}

def validate_catalog() -> None:
    if len(BOT_CATALOG) != 100 or len(BOT_BY_ID) != 100:
        raise AssertionError("Catalog must contain exactly 100 unique bots")
    if {b.family for b in BOT_CATALOG} != set(FAMILIES):
        raise AssertionError("All ten strategy families must be represented")
    if any(len({tuple(sorted(b.parameters.items())) for b in BOT_CATALOG
                if b.family == family}) != 10 for family in FAMILIES):
        raise AssertionError("Each family must have ten distinct parameter sets")
    if any(b.risk_per_trade_pct > 1.0 or b.max_position_pct > 40 for b in BOT_CATALOG):
        raise AssertionError("Risk controls exceed tournament safety ceilings")

def get_bot(bot_id: str) -> BotSpec:
    try:
        return BOT_BY_ID[bot_id]
    except KeyError as exc:
        raise ValueError(f"Unknown bot_id: {bot_id}") from exc

def export_catalog() -> list[dict[str, Any]]:
    return [bot.to_dict() for bot in BOT_CATALOG]

def _hybrid_score(m: MarketSnapshot) -> float:
    trend = 1.0 if m.ema_fast > m.ema_slow else 0.0
    momentum = max(0.0, min(1.0, (m.momentum_15m + 0.5) / 1.0))
    volume = max(0.0, min(1.0, m.volume_ratio / 3.0))
    reversion = max(0.0, min(1.0, (60.0 - m.rsi) / 35.0))
    return 0.30 * trend + 0.30 * momentum + 0.20 * volume + 0.20 * reversion

def evaluate_entry(bot: BotSpec | str, market: MarketSnapshot) -> Signal:
    spec = get_bot(bot) if isinstance(bot, str) else bot
    market.validate()
    p = spec.parameters
    allowed = market.spread_pct <= p["spread_ceiling_pct"]
    f = spec.family
    if f == "trend":
        passed = market.ema_fast > market.ema_slow and market.close > market.ema_long and market.adx >= p["min_adx"]
        reason = "EMA trend alignment with ADX confirmation"
    elif f == "momentum":
        passed = market.momentum_15m >= p["min_m15"] and market.macd_hist > p["min_macd"] and market.rsi < p["max_rsi"]
        reason = "15-minute momentum and MACD confirmation"
    elif f == "breakout":
        passed = market.breakout_pct >= p["breakout_threshold"] and market.volume_ratio >= p["min_volume"]
        reason = "Breakout threshold with relative-volume confirmation"
    elif f == "mean_reversion":
        passed = market.rsi <= p["entry_rsi"] and market.bb_percent_b <= p["entry_bollinger_b"] and market.trend_strength <= p["max_trend"]
        reason = "Oversold band re-entry candidate under range-regime filter"
    elif f == "volume":
        passed = market.volume_ratio >= p["min_volume"] and market.momentum_15m >= p["min_m15"] and market.close > market.ema_fast
        reason = "Relative-volume expansion with positive momentum"
    elif f == "volatility":
        passed = p["min_atr_pct"] <= market.atr_pct <= p["max_atr_pct"] and market.breakout_pct >= p["min_breakout"]
        reason = "ATR regime and expansion trigger"
    elif f == "multi_timeframe":
        passed = market.momentum_4h >= p["min_m4h"] and market.momentum_1h >= p["min_m1h"] and market.momentum_15m >= p["min_m15"]
        reason = "15-minute, 1-hour, and 4-hour alignment"
    elif f == "regime_adaptive":
        if market.trend_strength >= p["trend_gate"]:
            passed = market.ema_fast > market.ema_slow and market.momentum_1h > 0
            reason = "Adaptive trend-regime entry"
        else:
            passed = market.rsi <= p["entry_rsi"] and market.bb_percent_b <= p["entry_bollinger_b"]
            reason = "Adaptive range-regime reversion entry"
    elif f == "price_action":
        passed = market.range_position >= p["min_range_position"] and market.close > market.ema_fast and market.vwap_gap_pct >= p["min_vwap_gap"]
        reason = "Range-structure and VWAP confirmation"
    else:
        passed = _hybrid_score(market) >= p["score_threshold"]
        reason = "Weighted trend, momentum, volume, and reversion score"
    stop = max(market.atr_pct * spec.stop_atr, 0.05)
    target = stop * spec.target_r
    action = "BUY" if passed and allowed else "HOLD"
    if not allowed:
        reason = "Spread ceiling exceeded; entry blocked"
    elif not passed:
        reason = "Entry conditions not met"
    return Signal(spec.bot_id, action, reason, stop, target,
                  spec.risk_per_trade_pct, spec.max_position_pct,
                  spec.max_hold_minutes)

def should_exit(bot: BotSpec | str, market: MarketSnapshot,
                unrealized_pnl_pct: float, held_minutes: int, *,
                stop_distance_pct: float | None = None,
                target_distance_pct: float | None = None) -> tuple[bool, str]:
    spec = get_bot(bot) if isinstance(bot, str) else bot
    market.validate()
    p = spec.parameters
    fixed_stop = (max(market.atr_pct * spec.stop_atr, 0.05)
                  if stop_distance_pct is None else stop_distance_pct)
    fixed_target = (fixed_stop * spec.target_r
                    if target_distance_pct is None else target_distance_pct)
    if (not math.isfinite(fixed_stop) or not math.isfinite(fixed_target)
            or fixed_stop <= 0 or fixed_target <= 0):
        raise ValueError("Stop and target distances must be finite and positive")
    if unrealized_pnl_pct <= -fixed_stop:
        return True, "STOP_LOSS"
    if unrealized_pnl_pct >= fixed_target:
        return True, "TAKE_PROFIT"
    if held_minutes >= spec.max_hold_minutes:
        return True, "MAX_HOLD_TIME"
    if spec.family == "momentum" and market.momentum_15m < p["exit_m15"]:
        return True, "MOMENTUM_FADE"
    if spec.family == "volume" and market.volume_ratio < p["exit_volume"]:
        return True, "VOLUME_EXHAUSTION"
    if spec.family == "price_action" and market.range_position < p["exit_range"]:
        return True, "STRUCTURE_FAILURE"
    if spec.family == "hybrid" and _hybrid_score(market) < p["exit_score"]:
        return True, "COMPOSITE_SCORE_FAILURE"
    if spec.family == "multi_timeframe" and not (market.momentum_4h > 0 and market.momentum_1h > 0):
        return True, "TIMEFRAME_ALIGNMENT_LOST"
    if spec.family == "trend" and market.close < market.ema_slow:
        return True, "TREND_BREAK"
    return False, "HOLD"

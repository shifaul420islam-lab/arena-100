"""Fifty named ARENA 50 competitors mapped to distinct tested strategy profiles.

The strategy implementations are reused from arena100.strategies, but all
ARENA 50 IDs/configuration are isolated. No ARENA 100 files are modified.
"""
from dataclasses import replace
from arena100.strategies import BOT_CATALOG as SOURCE_CATALOG, BotSpec

BOT_NAMES = (
    "AtlasRotation", "WickReclaimer", "FibRetraceFalcon", "CloudSentinel",
    "TrendHelix", "VolumeDiver", "PivotPhoenix", "FlowAccumulator",
    "SARStriker", "KlingerPulse", "BreadthBeacon", "KalmanCompass",
    "HurstNavigator", "FractalEdge", "AroonSentinel", "VortexVoyager",
    "TRIXVector", "FisherTurn", "CCIFrontier", "ForceField",
    "EaseOfMotion", "ADLCompass", "ElderRay", "ChandeSurge",
    "PPOPathfinder", "KAMAAssassin", "T3Glider", "LinearChannel",
    "MedianPricePilot", "RangeExpansion", "CandlePressure",
    "ThreeBarReversal", "InsideBarSpring", "OutsideBarTrap",
    "TweezerTurn", "MarubozuDrive", "GaplessSession", "WeeklySeason",
    "VolTargetPilot", "CorrelationSentinel", "PairSpreadArb",
    "ResidualMomentum", "BetaNeutralRotor", "LiquidityVacuum",
    "TradeFlowImbalance", "OrderBookPressure", "AuctionReclaim",
    "RangeAcceptance", "RegimeEnsemble", "DrawdownGuardian",
)

if len(SOURCE_CATALOG) < len(BOT_NAMES):
    raise RuntimeError("Source strategy catalog does not contain 50 strategy profiles")

BOT_CATALOG: tuple[BotSpec, ...] = tuple(
    replace(SOURCE_CATALOG[(i // 5) * 10 + (i % 5)], bot_id=f"A50-{i+1:02d}", name=name)
    for i, name in enumerate(BOT_NAMES)
)
BOT_BY_ID = {bot.bot_id: bot for bot in BOT_CATALOG}

def validate_catalog() -> None:
    if len(BOT_CATALOG) != 50 or len(BOT_BY_ID) != 50:
        raise AssertionError("ARENA 50 must contain exactly 50 unique competitors")
    if len({b.name for b in BOT_CATALOG}) != 50:
        raise AssertionError("Competitor names must be unique")
    if {b.family for b in BOT_CATALOG} != {"trend", "momentum", "breakout", "mean_reversion", "volume", "volatility", "multi_timeframe", "regime_adaptive", "price_action", "hybrid"}:
        raise AssertionError("All ten strategy families must be represented")
    if len({tuple(sorted(b.parameters.items())) for b in BOT_CATALOG}) != 50:
        raise AssertionError("Each competitor must have a distinct parameter profile")
    if any(b.risk_per_trade_pct > 1.0 or b.max_position_pct > 40.0 for b in BOT_CATALOG):
        raise AssertionError("Strategy risk exceeds the inherited safety ceiling")

def get_bot(bot_id: str) -> BotSpec:
    try:
        return BOT_BY_ID[bot_id]
    except KeyError as exc:
        raise ValueError(f"Unknown ARENA 50 bot: {bot_id}") from exc

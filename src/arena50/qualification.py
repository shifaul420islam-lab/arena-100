"""Mandatory per-round participation checks."""
from dataclasses import dataclass
from .config import Arena50Config

@dataclass(frozen=True)
class Participation:
    qualified: bool
    completed_round_trips: int
    cumulative_buys_usd: float
    dollar_minutes: float
    reasons: tuple[str, ...]

def evaluate_participation(completed_round_trips: int, cumulative_buys_usd: float,
                           dollar_minutes: float,
                           config: Arena50Config | None = None) -> Participation:
    cfg = config or Arena50Config()
    reasons = []
    if completed_round_trips < cfg.minimum_completed_round_trips:
        reasons.append("NO_QUALIFYING_COMPLETED_TRADE")
    if cumulative_buys_usd < cfg.min_cumulative_buys_usd:
        reasons.append("BUY_VOLUME_FLOOR_NOT_MET")
    if dollar_minutes < cfg.min_dollar_minutes:
        reasons.append("EXPOSURE_FLOOR_NOT_MET")
    return Participation(not reasons, completed_round_trips,
                         cumulative_buys_usd, dollar_minutes, tuple(reasons))

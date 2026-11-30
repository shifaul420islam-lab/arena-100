"""Participation-floor evaluation."""
from dataclasses import dataclass
from .config import TournamentConfig

@dataclass(frozen=True)
class Qualification:
    qualified: bool
    buy_requirement_met: bool
    exposure_requirement_met: bool

def evaluate_qualification(cumulative_buys: float, dollar_minutes: float,
                           config: TournamentConfig | None = None) -> Qualification:
    cfg = config or TournamentConfig()
    buy_ok = cumulative_buys >= cfg.min_cumulative_buys
    exposure_ok = dollar_minutes >= cfg.min_dollar_minutes
    return Qualification(buy_ok and exposure_ok, buy_ok, exposure_ok)

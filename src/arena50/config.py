"""Official Tournament 03 rules, isolated from ARENA 50 configuration."""
from dataclasses import dataclass

OFFICIAL_SCOPE = ("R1g", "R2a", "R3a", "R4a", "R5a", "R6a", "R7b")
RANKING_ROUNDS = ("R1g",)\nKNOCKOUT_ROUNDS = OFFICIAL_SCOPE[1:]
# R2a is the 50-entry opening stage: 18 matches + 14 seeded byes = 32.
ROUND_ENTRANTS = (50, 32, 16, 8, 4, 2)
ROUND_ADVANCERS = (32, 16, 8, 4, 2, 1)
FIRST_ROUND_BYES = 14
FIRST_ROUND_MATCHES = 18
QUARTERFINAL_ONWARD = frozenset(("R5a", "R6a", "R7b"))

@dataclass(frozen=True)
class Arena50Config:
    bot_count: int = 50
    starting_cash: float = 100.0
    round_minutes: int = 60
    observation_seconds: int = 20
    buy_fee_rate: float = 0.005
    sell_fee_rate: float = 0.005
    min_cumulative_buys_usd: float = 50.0
    min_dollar_minutes: float = 1000.0
    minimum_completed_round_trips: int = 1
    market_provider: str = "DexScreener"

    def __post_init__(self):
        if self.bot_count != 50:
            raise ValueError("ARENA 50 requires exactly 50 competitor bots")
        if self.starting_cash != 100.0:
            raise ValueError("Tournament 03 bankroll is exactly $100 per bot per round")
        if self.round_minutes != 60 or self.observation_seconds != 20:
            raise ValueError("Knockout rounds are 60 minutes with 20-second observations")
        if self.buy_fee_rate != 0.005 or self.sell_fee_rate != 0.005:
            raise ValueError("Buy and sell fees must each be 0.5%")
        if self.min_cumulative_buys_usd != 50.0 or self.min_dollar_minutes != 1000.0:
            raise ValueError("Participation floors are $50 buys and 1,000 dollar-minutes")
        if self.minimum_completed_round_trips != 1:
            raise ValueError("Every competitor must complete at least one round trip per round")

def knockout_readiness(seed_count: int) -> tuple[bool, str]:
    """Validate the accepted 50-competitor field; no phantom seeds are allowed."""
    if seed_count != 50:
        return False, f"Knockout blocked: ARENA 50 requires exactly 50 canonical seeds; received {seed_count}."
    return True, "50 canonical seeds verified; 14 first-round byes and 18 opening matches."

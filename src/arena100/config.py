"""Canonical tournament constants."""
from dataclasses import dataclass

OFFICIAL_ROUNDS = ("R1g", "R2a", "R3a", "R4a", "R5a", "R6a", "R7b")
KNOCKOUT_ROUNDS = OFFICIAL_ROUNDS[1:]
QUARTERFINAL_ONWARD = frozenset(("R5a", "R6a", "R7b"))

@dataclass(frozen=True)
class TournamentConfig:
    bot_slots: int = 100
    accepted_r1g_qualifiers: int = 73
    knockout_seeds: int = 64
    starting_cash: float = 1000.0
    round_minutes: int = 60
    observation_seconds: int = 20
    buy_fee_rate: float = 0.005
    sell_fee_rate: float = 0.005
    min_cumulative_buys: float = 100.0
    min_dollar_minutes: float = 1000.0
    market_universe: str = "HYBRID_BINANCE_SPOT_PLUS_DEXSCREENER_DISCOVERY"

    def __post_init__(self):
        if self.bot_slots != 100:
            raise ValueError("ARENA 100 requires exactly 100 bot slots")
        if self.accepted_r1g_qualifiers != 73 or self.knockout_seeds != 64:
            raise ValueError("Canonical R1g rules are 73 qualifiers and 64 seeds")
        if self.starting_cash <= 0 or self.round_minutes <= 0:
            raise ValueError("Bankroll and round duration must be positive")
        if not 0 <= self.buy_fee_rate < 1 or not 0 <= self.sell_fee_rate < 1:
            raise ValueError("Fee rates must be between 0 and 1")

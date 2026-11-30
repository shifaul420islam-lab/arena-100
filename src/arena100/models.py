"""Typed records used by tournament calculations."""
from dataclasses import dataclass, field

@dataclass(frozen=True)
class Trade:
    side: str
    quote_amount: float
    price: float
    timestamp_seconds: int
    network_fee: float = 0.0

    def __post_init__(self):
        if self.side not in ("BUY", "SELL"):
            raise ValueError("side must be BUY or SELL")
        if self.quote_amount <= 0 or self.price <= 0 or self.timestamp_seconds < 0:
            raise ValueError("trade amount, price, and timestamp must be valid")
        if self.network_fee < 0:
            raise ValueError("network_fee cannot be negative")

@dataclass
class RoundResult:
    bot_id: str
    round_id: str
    seed: int | None
    starting_cash: float = 1000.0
    ending_equity: float = 1000.0
    cumulative_buys: float = 0.0
    dollar_minutes: float = 0.0
    qualified: bool = False
    trades: list[Trade] = field(default_factory=list)
    network_fees: float = 0.0

    @property
    def pnl(self) -> float:
        return self.ending_equity - self.starting_cash

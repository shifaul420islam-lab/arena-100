"""Validation for executable DEX bid/ask quotes.

A quote must come from a real provider and represent both sides at the same
requested notional. Pool fee, reserve ratio, and last-traded price are not
substitutes for an executable bid/ask quote.
"""
from __future__ import annotations

from dataclasses import dataclass
import math


@dataclass(frozen=True)
class ExecutableQuote:
    market_id: str
    base_symbol: str
    quote_symbol: str
    bid_price: float
    ask_price: float
    notional_usd: float
    observed_at_seconds: int
    provider: str

    def __post_init__(self) -> None:
        if not self.market_id or not self.base_symbol or not self.quote_symbol:
            raise ValueError("Market and token identities are required")
        if not self.provider.strip():
            raise ValueError("Quote provider identity is required")
        numeric = (self.bid_price, self.ask_price, self.notional_usd)
        if any(not math.isfinite(value) for value in numeric):
            raise ValueError("Quote prices and notional must be finite")
        if self.bid_price <= 0 or self.ask_price <= 0:
            raise ValueError("Bid and ask prices must be positive")
        if self.ask_price < self.bid_price:
            raise ValueError("Ask cannot be below bid")
        if self.notional_usd <= 0 or self.observed_at_seconds <= 0:
            raise ValueError("Quote notional and timestamp must be positive")

    @property
    def mid_price(self) -> float:
        return (self.bid_price + self.ask_price) / 2.0

    @property
    def spread_pct(self) -> float:
        """Full bid/ask spread as a percentage of midpoint."""
        return (self.ask_price - self.bid_price) / self.mid_price * 100.0

    def require_fresh(self, now_seconds: int, max_age_seconds: int = 30) -> float:
        if now_seconds <= 0 or max_age_seconds < 0:
            raise ValueError("Current time must be positive and max age non-negative")
        age = now_seconds - self.observed_at_seconds
        if age < 0:
            raise ValueError("Quote timestamp is in the future")
        if age > max_age_seconds:
            raise ValueError("Executable quote is stale")
        return self.spread_pct

"""Hybrid market-universe orchestration.

Binance Spot symbols are the executable exchange universe. DexScreener is a
separate cross-chain discovery feed. A DEX discovery row is never promoted to
a tradable/paper-fill market merely because its ticker symbol resembles a
Binance asset; it needs its own verified executable quote and candle source.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from arena100.binance_market_data import BinanceBookTicker, BinanceSpotClient, BinanceSymbol
from arena100.market_data import DiscoveryResult, MarketDiscovery


@dataclass(frozen=True)
class HybridMarketSnapshot:
    observed_at: str
    binance_spot_symbols: tuple[BinanceSymbol, ...]
    dex_discovery: DiscoveryResult
    binance_provider: str = "binance_spot_public_market_data"
    dex_provider: str = "dexscreener_discovery_only"

    @property
    def binance_symbol_count(self) -> int:
        return len(self.binance_spot_symbols)

    @property
    def dex_pair_count(self) -> int:
        return self.dex_discovery.eligible_pair_count


class HybridMarketUniverse:
    """Collect both feeds without conflating their market identities."""

    def __init__(self, binance: BinanceSpotClient | None = None,
                 dexscreener: MarketDiscovery | None = None):
        self.binance = binance or BinanceSpotClient()
        self.dexscreener = dexscreener or MarketDiscovery()

    def collect(self) -> HybridMarketSnapshot:
        # Fail the cycle if either required discovery source fails; never emit
        # a deceptively complete hybrid snapshot with a missing provider.
        symbols = tuple(self.binance.spot_symbols(stable_quotes_only=True))
        dex = self.dexscreener.collect()
        return HybridMarketSnapshot(
            observed_at=dex.observed_at,
            binance_spot_symbols=symbols,
            dex_discovery=dex,
        )

    def fetch_binance_book(self, symbol: str, now_seconds: int,
                           max_age_seconds: int = 10) -> BinanceBookTicker:
        ticker = self.binance.book_ticker(symbol)
        ticker.require_fresh(now_seconds, max_age_seconds)
        return ticker

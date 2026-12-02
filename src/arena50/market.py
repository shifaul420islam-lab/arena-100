"""Read-only 20-second DexScreener market observation service for ARENA 50.

Discovery is performed separately from observation refresh. Only already-selected
pair IDs are refreshed on the 20-second cadence to avoid repeating broad discovery
and exhausting public API limits. No wallet, signing, order or execution code exists.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any, Callable
import time

from arena100.market_data import DexScreenerClient, MarketDiscovery, PairFilters, normalize_pair

@dataclass(frozen=True)
class TrackedPair:
    chain_id: str
    pair_address: str

@dataclass(frozen=True)
class PriceObservation:
    observed_at: str
    chain_id: str
    pair_address: str
    base_symbol: str
    quote_symbol: str
    price_usd: float
    liquidity_usd: float
    volume_24h_usd: float
    source_url: str
    stale: bool = False

STABLE_BASE_SYMBOLS = frozenset({
    "USDC", "USDT", "DAI", "USDE", "USDS", "FRAX", "TUSD",
    "FDUSD", "PYUSD", "LUSD", "USDP", "GUSD", "USDBC",
    "USDC.E", "EURC", "USD0",
})

class MarketObservationError(RuntimeError):
    pass

class Arena50Market:
    def __init__(self, client: DexScreenerClient | None = None,
                 interval_seconds: int = 20, clock: Callable[[], float] = time.time):
        if interval_seconds < 20:
            raise ValueError("ARENA 50 observation interval cannot be below 20 seconds")
        self.client = client or DexScreenerClient()
        self.interval_seconds = interval_seconds
        self.clock = clock
        self.tracked: list[TrackedPair] = []
        self.discovered_pairs: list[Any] = []
        self.last_observed: dict[tuple[str, str], PriceObservation] = {}

    def discover(self, filters: PairFilters | None = None,
                 queries: tuple[str, ...] = ("USDC", "USDT", "WETH", "SOL", "BNB", "ETH"),
                 max_token_expansions: int = 30) -> list[TrackedPair]:
        result = MarketDiscovery(client=self.client, filters=filters or PairFilters(),
                                 queries=queries,
                                 max_token_expansions=max_token_expansions).collect()
        self.discovered_pairs = list(result.observations)
        self.tracked = [TrackedPair(p.chain_id, p.pair_address)
                        for p in self.discovered_pairs]
        return list(self.tracked)

    def set_tracked_pairs(self, pairs: list[TrackedPair]) -> None:
        keys = [(p.chain_id, p.pair_address) for p in pairs]
        if len(keys) != len(set(keys)):
            raise ValueError("Tracked market pairs must be unique")
        self.tracked = list(pairs)

    def refresh(self) -> list[PriceObservation]:
        if not self.tracked:
            raise MarketObservationError("No tracked pairs; perform discovery or set pairs first")
        now = datetime.fromtimestamp(self.clock(), tz=timezone.utc).isoformat()
        observations = []
        # DexScreener pair endpoint accepts a comma-separated set for one chain.
        by_chain: dict[str, list[str]] = {}
        for item in self.tracked:
            by_chain.setdefault(item.chain_id, []).append(item.pair_address)
        for chain_id, addresses in by_chain.items():
            for offset in range(0, len(addresses), 30):
                batch = addresses[offset:offset + 30]
                payload = self.client._get(
                    f"/latest/dex/pairs/{chain_id}/" + ",".join(batch))
                rows = payload.get("pairs", []) if isinstance(payload, dict) else []
                returned = {(str(row.get("chainId")), str(row.get("pairAddress"))): row
                            for row in rows if isinstance(row, dict)}
                for address in batch:
                    key = (chain_id, address)
                    row = returned.get(key)
                    if row is None:
                        continue
                    try:
                        pair = normalize_pair(row, now, "tracked_pair_refresh")
                    except (KeyError, TypeError, ValueError):
                        continue
                    obs = PriceObservation(
                        observed_at=now, chain_id=pair.chain_id,
                        pair_address=pair.pair_address,
                        base_symbol=pair.base_symbol, quote_symbol=pair.quote_symbol,
                        price_usd=pair.price_usd, liquidity_usd=pair.liquidity_usd,
                        volume_24h_usd=pair.volume_24h_usd, source_url=pair.pair_url)
                    self.last_observed[key] = obs
                    observations.append(obs)
        if not observations:
            raise MarketObservationError("No tracked pair observations returned by DexScreener")
        return observations

    def fresh_observations(self, max_age_seconds: int = 45) -> list[PriceObservation]:
        now = self.clock()
        fresh = []
        for item in self.last_observed.values():
            observed = datetime.fromisoformat(item.observed_at).timestamp()
            if now - observed <= max_age_seconds:
                fresh.append(item)
        return fresh

    def health(self, max_age_seconds: int = 45) -> dict[str, Any]:
        fresh = self.fresh_observations(max_age_seconds)
        return {
            "provider": "DexScreener",
            "target_interval_seconds": self.interval_seconds,
            "tracked_pairs": len(self.tracked),
            "last_observed_pairs": len(self.last_observed),
            "fresh_pairs": len(fresh),
            "stale_pairs": max(0, len(self.last_observed) - len(fresh)),
            "healthy": bool(fresh) and len(fresh) == len(self.last_observed),
            "execution_enabled": False,
        }

    @staticmethod
    def serialize(observations: list[PriceObservation]) -> list[dict[str, Any]]:
        return [asdict(item) for item in observations]

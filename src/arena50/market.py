"""Read-only 20-second DexScreener market observation service for ARENA 50.

Discovery starts from DexScreener's rolling token profile/boost feeds and expands
those tokens into their available pools. It does not pin the tournament to a
hand-picked list of coin symbols. Only supported, quality-filtered USD-quoted
markets with an executable route can reach the paper strategy layer.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any, Callable
import time

from arena100.market_data import DexScreenerClient, MarketDiscovery, PairFilters, normalize_pair

# A broad feed expansion, not a fixed coin-symbol whitelist. DexScreener's public
# feeds are rolling discovery sources, not an exhaustive global token directory.
ARENA50_TOKEN_DISCOVERY_EXPANSIONS = 250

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
    "USDC.E", "EURC", "USD0", "BUSD", "USD1",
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
        self.discovery_diagnostics: dict[str, Any] = {}

    def discover(self, filters: PairFilters | None = None,
                 queries: tuple[str, ...] = (),
                 max_token_expansions: int = ARENA50_TOKEN_DISCOVERY_EXPANSIONS) -> list[TrackedPair]:
        """Discover pools from rotating token feeds, without a coin ticker allowlist."""
        result = MarketDiscovery(client=self.client, filters=filters or PairFilters(),
                                 queries=queries,
                                 max_token_expansions=max_token_expansions).collect()
        self.discovered_pairs = list(result.observations)
        self.tracked = [TrackedPair(p.chain_id, p.pair_address)
                        for p in self.discovered_pairs]
        self.discovery_diagnostics = {
            "source": "DexScreener latest token profile and boost feeds",
            "symbol_search_queries": list(queries),
            "token_expansion_limit": max_token_expansions,
            "raw_pairs": result.raw_pair_count,
            "eligible_pairs": result.eligible_pair_count,
            "chains": result.chain_ids,
            "coverage_note": "Broad rolling discovery; DexScreener does not expose an exhaustive global token/pair listing.",
        }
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
        # The batch endpoint can occasionally omit one tracked pool even
        # when the rest of the response is fresh. Retry only those missing
        # pools individually once; never reuse an old cached observation as
        # if it were refreshed in this cycle.
        returned_keys = {(row.chain_id, row.pair_address) for row in observations}
        for item in self.tracked:
            key = (item.chain_id, item.pair_address)
            if key in returned_keys:
                continue
            payload = self.client._get(
                f"/latest/dex/pairs/{item.chain_id}/{item.pair_address}"
            )
            rows = payload.get("pairs", []) if isinstance(payload, dict) else []
            row = next((
                candidate for candidate in rows
                if isinstance(candidate, dict)
                and str(candidate.get("chainId")) == item.chain_id
                and str(candidate.get("pairAddress")) == item.pair_address
            ), None)
            if row is None:
                continue
            try:
                pair = normalize_pair(row, now, "tracked_pair_refresh_retry")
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
            returned_keys.add(key)
        if not observations:
            raise MarketObservationError("No tracked pair observations returned by DexScreener")
        self.last_refresh_missing_pairs = [
            {"chain_id": item.chain_id, "pair_address": item.pair_address}
            for item in self.tracked
            if (item.chain_id, item.pair_address) not in returned_keys
        ]
        return observations

    def fresh_observations(self, max_age_seconds: int = 45) -> list[PriceObservation]:
        now = self.clock()
        fresh = []
        tracked_keys = {(item.chain_id, item.pair_address) for item in self.tracked}
        for key in tracked_keys:
            item = self.last_observed.get(key)
            if item is None:
                continue
            observed = datetime.fromisoformat(item.observed_at).timestamp()
            if 0 <= now - observed <= max_age_seconds:
                fresh.append(item)
        return fresh

    def health(self, max_age_seconds: int = 45) -> dict[str, Any]:
        fresh = self.fresh_observations(max_age_seconds)
        fresh_keys = {(item.chain_id, item.pair_address) for item in fresh}
        missing = [
            {"chain_id": item.chain_id, "pair_address": item.pair_address}
            for item in self.tracked
            if (item.chain_id, item.pair_address) not in fresh_keys
        ]
        return {
            "provider": "DexScreener",
            "target_interval_seconds": self.interval_seconds,
            "tracked_pairs": len(self.tracked),
            "last_observed_pairs": len(self.last_observed),
            "fresh_pairs": len(fresh),
            "stale_pairs": len(missing),
            "missing_or_stale_pairs": missing,
            "healthy": bool(self.tracked) and not missing,
            "execution_enabled": False,
        }

    @staticmethod
    def serialize(observations: list[PriceObservation]) -> list[dict[str, Any]]:
        return [asdict(item) for item in observations]

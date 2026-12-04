"""Read-only DexScreener discovery and pair-observation pipeline.

DexScreener does not expose a documented global endpoint listing every chain or
every pair. Discovery therefore combines its public latest profile/boost feeds
with broad quote-asset searches. Chain IDs are retained dynamically; coverage
must not be described as an exhaustive global listing.
"""
from __future__ import annotations

import argparse
import json
import math
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

BASE_URL = "https://api.dexscreener.com"
# Search terms seed discovery only; token-profile/boost expansion remains dynamic.
# This is not a trading whitelist: every eligible provider-supported market found
# by the rolling feeds and searches is considered by the same quality and quote gates.
DISCOVERY_QUERIES = (
    "USDC", "USDT", "WETH", "SOL", "BNB", "ETH",
    "BTC", "XRP", "DOGE", "ADA", "LINK", "AVAX", "TRX", "TON",
    "SUI", "PEPE", "UNI", "AAVE", "NEAR", "ARB", "OP", "LTC",
    "BCH", "DOT", "ATOM", "SHIB", "MATIC", "FET", "INJ", "APT",
    "SEI", "TIA", "RENDER", "ONDO", "JUP", "WLD", "CRV", "MKR",
)
STABLE_QUOTES = frozenset({"USDC", "USDT", "USDE", "DAI", "FDUSD", "USDS", "TUSD", "USDP", "PYUSD", "BUSD", "USD1"})

@dataclass(frozen=True)
class PairFilters:
    min_liquidity_usd: float = 25_000.0
    min_volume_24h_usd: float = 10_000.0
    min_h1_transactions: int = 1
    min_pair_age_minutes: int = 60
    require_stable_quote: bool = True

@dataclass(frozen=True)
class PairObservation:
    observed_at: str
    chain_id: str
    dex_id: str
    pair_address: str
    pair_url: str
    base_symbol: str
    base_address: str
    quote_symbol: str
    quote_address: str
    price_usd: float
    liquidity_usd: float
    volume_24h_usd: float
    h1_buys: int
    h1_sells: int
    h1_price_change_pct: float | None
    pair_created_at_ms: int | None
    source: str

@dataclass
class DiscoveryResult:
    observed_at: str
    raw_pair_count: int
    eligible_pair_count: int
    chain_ids: list[str]
    observations: list[PairObservation]
    rejected: dict[str, int]
    requests: int

class DexScreenerError(RuntimeError):
    pass

class DexScreenerClient:
    """Public, unauthenticated client with separate endpoint-tier pacing."""
    def __init__(self, timeout: float = 12.0, max_retries: int = 2,
                 opener: Callable[..., Any] | None = None,
                 clock: Callable[[], float] = time.monotonic,
                 sleeper: Callable[[float], None] = time.sleep):
        if timeout <= 0 or max_retries < 0:
            raise ValueError("timeout must be positive and max_retries cannot be negative")
        self.timeout = timeout
        self.max_retries = max_retries
        self.opener = opener or urlopen
        self.clock = clock
        self.sleeper = sleeper
        self._last_request: dict[str, float] = {}
        self.request_count = 0

    def _get(self, path: str, params: dict[str, str] | None = None,
             tier: str = "dex") -> Any:
        # Pace every attempt, including retries, below the published limits.
        spacing = 0.22 if tier == "dex" else 1.05
        url = BASE_URL + path
        if params:
            url += "?" + urlencode(params)
        request = Request(url, headers={"Accept": "application/json",
                                         "User-Agent": "ARENA100-research/0.1"})
        last_error: Exception | None = None
        for attempt in range(self.max_retries + 1):
            previous = self._last_request.get(tier)
            if previous is not None:
                delay = spacing - (self.clock() - previous)
                if delay > 0:
                    self.sleeper(delay)
            # Record the attempt before opening so a failed request is paced too.
            self._last_request[tier] = self.clock()
            self.request_count += 1
            try:
                with self.opener(request, timeout=self.timeout) as response:
                    status = getattr(response, "status", 200)
                    if status != 200:
                        raise DexScreenerError(f"DexScreener HTTP {status}")
                    return json.loads(response.read().decode("utf-8"))
            except HTTPError as exc:
                if exc.code != 429 and exc.code < 500:
                    raise DexScreenerError(f"DexScreener HTTP {exc.code}") from exc
                last_error = exc
            except (URLError, TimeoutError, OSError) as exc:
                last_error = exc
            except ValueError as exc:
                raise DexScreenerError(f"DexScreener returned invalid JSON: {exc}") from exc
            if attempt < self.max_retries:
                # Short bounded backoff; the next attempt also observes endpoint pacing.
                self.sleeper(0.75 * (2 ** attempt))
        raise DexScreenerError(
            f"DexScreener request failed after {self.max_retries + 1} attempts: {last_error}"
        ) from last_error

    def latest_profiles(self) -> list[dict[str, Any]]:
        data = self._get("/token-profiles/latest/v1", tier="slow")
        return data if isinstance(data, list) else []

    def latest_boosts(self) -> list[dict[str, Any]]:
        data = self._get("/token-boosts/latest/v1", tier="slow")
        return data if isinstance(data, list) else []

    def search_pairs(self, query: str) -> list[dict[str, Any]]:
        data = self._get("/latest/dex/search", {"q": query})
        pairs = data.get("pairs", []) if isinstance(data, dict) else []
        return pairs if isinstance(pairs, list) else []

    def token_pairs(self, chain_id: str, token_address: str) -> list[dict[str, Any]]:
        data = self._get(f"/token-pairs/v1/{chain_id}/{token_address}")
        return data if isinstance(data, list) else []

def _number(value: Any) -> float | None:
    try:
        result = float(value)
        return result if math.isfinite(result) else None
    except (TypeError, ValueError):
        return None

def _int(value: Any) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0

def pair_rejection(pair: dict[str, Any], filters: PairFilters,
                   now_ms: int) -> str | None:
    if not isinstance(pair, dict):
        return "invalid_pair"
    chain = pair.get("chainId")
    pair_address = pair.get("pairAddress")
    base, quote = pair.get("baseToken"), pair.get("quoteToken")
    if (
        not isinstance(chain, str) or not chain.strip()
        or not isinstance(pair_address, str) or not pair_address.strip()
        or not isinstance(base, dict) or not isinstance(quote, dict)
        or not isinstance(base.get("address"), str) or not base["address"].strip()
        or not isinstance(quote.get("address"), str) or not quote["address"].strip()
    ):
        return "missing_identity"
    price = _number(pair.get("priceUsd"))
    if price is None or price <= 0:
        return "invalid_price"
    liquidity = pair.get("liquidity") or {}
    liquidity_usd = _number(liquidity.get("usd")) if isinstance(liquidity, dict) else None
    if liquidity_usd is None or liquidity_usd < filters.min_liquidity_usd:
        return "low_or_missing_liquidity"
    volume = pair.get("volume") or {}
    volume_24h = _number(volume.get("h24")) if isinstance(volume, dict) else None
    if volume_24h is None or volume_24h < filters.min_volume_24h_usd:
        return "low_or_missing_volume"
    txns = pair.get("txns") or {}
    h1 = txns.get("h1") if isinstance(txns, dict) else {}
    if not isinstance(h1, dict) or _int(h1.get("buys")) + _int(h1.get("sells")) < filters.min_h1_transactions:
        return "insufficient_h1_transactions"
    if filters.require_stable_quote and str(quote.get("symbol", "")).upper() not in STABLE_QUOTES:
        return "non_stable_quote"
    created = _int(pair.get("pairCreatedAt"))
    if not created or now_ms - created < filters.min_pair_age_minutes * 60_000:
        return "pair_too_new_or_unknown_age"
    return None

def normalize_pair(pair: dict[str, Any], observed_at: str,
                   source: str) -> PairObservation:
    base, quote = pair["baseToken"], pair["quoteToken"]
    liquidity, volume = pair.get("liquidity") or {}, pair.get("volume") or {}
    txns = (pair.get("txns") or {}).get("h1") or {}
    change = (pair.get("priceChange") or {}).get("h1")
    return PairObservation(
        observed_at=observed_at,
        chain_id=str(pair["chainId"]),
        dex_id=str(pair.get("dexId") or ""),
        pair_address=str(pair["pairAddress"]),
        pair_url=str(pair.get("url") or ""),
        base_symbol=str(base.get("symbol") or ""),
        base_address=str(base.get("address") or ""),
        quote_symbol=str(quote.get("symbol") or ""),
        quote_address=str(quote.get("address") or ""),
        price_usd=float(pair["priceUsd"]),
        liquidity_usd=float(liquidity["usd"]),
        volume_24h_usd=float(volume["h24"]),
        h1_buys=_int(txns.get("buys")),
        h1_sells=_int(txns.get("sells")),
        h1_price_change_pct=_number(change),
        pair_created_at_ms=_int(pair.get("pairCreatedAt")) or None,
        source=source,
    )

class MarketDiscovery:
    def __init__(self, client: DexScreenerClient | None = None,
                 filters: PairFilters | None = None,
                 queries: tuple[str, ...] = DISCOVERY_QUERIES,
                 max_token_expansions: int = 30):
        self.client = client or DexScreenerClient()
        self.filters = filters or PairFilters()
        self.queries = queries
        if max_token_expansions < 0:
            raise ValueError("max_token_expansions cannot be negative")
        self.max_token_expansions = max_token_expansions

    def collect(self) -> DiscoveryResult:
        request_count_before = self.client.request_count
        now = datetime.now(timezone.utc)
        observed_at = now.isoformat()
        now_ms = int(now.timestamp() * 1000)
        # Promotion feeds are discovery sources only, never a trading signal.
        discovered_tokens: dict[tuple[str, str], str] = {}
        for source, feed in (("profile_feed", self.client.latest_profiles),
                             ("boost_feed", self.client.latest_boosts)):
            for item in feed():
                if isinstance(item, dict) and item.get("chainId") and item.get("tokenAddress"):
                    discovered_tokens[(str(item["chainId"]), str(item["tokenAddress"]))] = source

        raw: dict[tuple[str, str, str], tuple[dict[str, Any], str]] = {}
        for query in self.queries:
            for pair in self.client.search_pairs(query):
                if isinstance(pair, dict) and pair.get("chainId") and pair.get("pairAddress"):
                    key = (str(pair["chainId"]), str(pair["pairAddress"]))
                    raw[key] = (pair, f"search:{query}")
        # Expand profile/boost tokens into their pools. API calls remain bounded
        # by endpoint pacing; each token gets one token-pairs request per cycle.
        for (chain, address), source in list(discovered_tokens.items())[:self.max_token_expansions]:
            for pair in self.client.token_pairs(chain, address):
                if isinstance(pair, dict) and pair.get("pairAddress"):
                    key = (str(pair.get("chainId", chain)), str(pair["pairAddress"]))
                    raw[key] = (pair, source)

        eligible, rejected = [], {}
        for pair, source in raw.values():
            reason = pair_rejection(pair, self.filters, now_ms)
            if reason:
                rejected[reason] = rejected.get(reason, 0) + 1
                continue
            try:
                eligible.append(normalize_pair(pair, observed_at, source))
            except (KeyError, TypeError, ValueError):
                rejected["normalization_error"] = rejected.get("normalization_error", 0) + 1
        eligible.sort(key=lambda p: (p.chain_id, p.pair_address))
        chains = sorted({p.chain_id for p in eligible})
        return DiscoveryResult(observed_at, len(raw), len(eligible), chains,
                               eligible, rejected, self.client.request_count - request_count_before)

def append_observation_file(path: str | Path, result: DiscoveryResult) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    record = {
        "observed_at": result.observed_at,
        "raw_pair_count": result.raw_pair_count,
        "eligible_pair_count": result.eligible_pair_count,
        "chain_ids": result.chain_ids,
        "rejected": result.rejected,
        "requests": result.requests,
        "observations": [asdict(item) for item in result.observations],
    }
    with target.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, sort_keys=True, separators=(",", ":")) + "\n")

def main() -> None:
    parser = argparse.ArgumentParser(description="ARENA 100 read-only DexScreener collector")
    parser.add_argument("--once", action="store_true", help="collect one discovery snapshot")
    parser.add_argument("--interval", type=int, default=20, help="seconds between observation cycles")
    parser.add_argument("--output", default="data/market/observations.jsonl")
    parser.add_argument("--min-liquidity", type=float, default=25_000)
    parser.add_argument("--min-volume-24h", type=float, default=10_000)
    args = parser.parse_args()
    if args.interval < 20:
        parser.error("--interval cannot be below the tournament's 20-second cadence")
    filters = PairFilters(min_liquidity_usd=args.min_liquidity,
                          min_volume_24h_usd=args.min_volume_24h)
    while True:
        result = MarketDiscovery(filters=filters).collect()
        append_observation_file(args.output, result)
        print(json.dumps({
            "observed_at": result.observed_at,
            "raw_pairs": result.raw_pair_count,
            "eligible_pairs": result.eligible_pair_count,
            "chains_seen": result.chain_ids,
            "rejected": result.rejected,
            "requests": result.requests,
            "output": args.output,
        }, sort_keys=True), flush=True)
        if args.once:
            break
        time.sleep(max(0, args.interval))

if __name__ == "__main__":
    main()

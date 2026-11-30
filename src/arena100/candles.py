"""GeckoTerminal OHLCV access for real, timestamped DEX candles.

The public API is beta and cached; callers must not treat repeated fetch times
as proof of fresh underlying candles. This module never fabricates candle data.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

BASE_URL = "https://api.geckoterminal.com/api/v2"
ACCEPT = "application/json;version=20230203"

# DexScreener chain IDs and GeckoTerminal network IDs are not identical.
# Unknown chains are rejected explicitly rather than guessed.
DEX_TO_GECKO_NETWORK = {
    "ethereum": "eth",
    "eth": "eth",
    "solana": "solana",
    "base": "base",
    "bsc": "bsc",
    "polygon": "polygon_pos",
    "polygon_pos": "polygon_pos",
    "arbitrum": "arbitrum",
    "optimism": "optimism",
    "avalanche": "avax",
    "avax": "avax",
    "fantom": "ftm",
    "ftm": "ftm",
    "linea": "linea",
    "scroll": "scroll",
    "zksync": "zksync",
    "mantle": "mantle",
    "cronos": "cronos",
    "gnosis": "xdai",
    "celo": "celo",
    "sei": "sei-network",
    "sonic": "sonic",
    "blast": "blast",
    "mode": "mode",
    "ronin": "ronin",
    "worldchain": "world-chain",
}

@dataclass(frozen=True)
class Candle:
    timestamp: int
    open: float
    high: float
    low: float
    close: float
    volume_usd: float

    def __post_init__(self):
        if self.timestamp <= 0 or min(self.open, self.high, self.low, self.close) <= 0:
            raise ValueError("Candle timestamp and prices must be positive")
        if self.high < max(self.open, self.close, self.low):
            raise ValueError("Candle high is inconsistent")
        if self.low > min(self.open, self.close, self.high):
            raise ValueError("Candle low is inconsistent")
        if self.volume_usd < 0:
            raise ValueError("Candle volume cannot be negative")

class GeckoTerminalError(RuntimeError):
    pass

def gecko_network_for_dex_chain(chain_id: str) -> str:
    try:
        return DEX_TO_GECKO_NETWORK[chain_id.lower()]
    except KeyError as exc:
        raise ValueError(f"No verified GeckoTerminal network mapping for chain: {chain_id}") from exc

class GeckoTerminalClient:
    """Public client paced to <= 9 requests/minute (API docs say ~10/minute)."""
    def __init__(self, opener: Callable[..., Any] | None = None,
                 clock: Callable[[], float] = time.monotonic,
                 sleeper: Callable[[float], None] = time.sleep,
                 timeout: float = 15.0):
        self.opener = opener or urlopen
        self.clock, self.sleeper, self.timeout = clock, sleeper, timeout
        self.last_request: float | None = None
        self.request_count = 0

    def fetch_pool_ohlcv(self, chain_id: str, pool_address: str,
                         timeframe: str = "minute", aggregate: int = 15,
                         limit: int = 250, now_seconds: int | None = None) -> list[Candle]:
        network = gecko_network_for_dex_chain(chain_id)
        if timeframe not in ("minute", "hour", "day"):
            raise ValueError("timeframe must be minute, hour, or day")
        allowed = {"minute": (1, 5, 15), "hour": (1, 4, 12), "day": (1,)}
        if aggregate not in allowed[timeframe]:
            raise ValueError(f"Unsupported {timeframe} aggregate: {aggregate}")
        if not 1 <= limit <= 1000:
            raise ValueError("limit must be between 1 and 1000")
        if not pool_address or "/" in pool_address:
            raise ValueError("pool_address is required and must be a path segment")
        params = urlencode({"aggregate": str(aggregate), "limit": str(limit),
                            "currency": "usd", "token": "base",
                            "include_empty_intervals": "false"})
        url = f"{BASE_URL}/networks/{network}/pools/{pool_address}/ohlcv/{timeframe}?{params}"
        # Public GeckoTerminal docs indicate approximately 10 requests/minute.
        if self.last_request is not None:
            wait = 6.2 - (self.clock() - self.last_request)
            if wait > 0:
                self.sleeper(wait)
        request = Request(url, headers={"Accept": ACCEPT, "User-Agent": "ARENA100-research/0.1"})
        try:
            with self.opener(request, timeout=self.timeout) as response:
                status = getattr(response, "status", 200)
                if status != 200:
                    raise GeckoTerminalError(f"GeckoTerminal HTTP {status}")
                payload = json.loads(response.read().decode("utf-8"))
        except HTTPError as exc:
            raise GeckoTerminalError(f"GeckoTerminal HTTP {exc.code}") from exc
        except (URLError, TimeoutError, OSError, ValueError) as exc:
            raise GeckoTerminalError(f"GeckoTerminal request failed: {exc}") from exc
        self.last_request = self.clock()
        self.request_count += 1
        try:
            rows = payload["data"]["attributes"]["ohlcv_list"]
        except (KeyError, TypeError) as exc:
            raise GeckoTerminalError("Malformed OHLCV response") from exc
        candles = []
        for row in rows:
            if not isinstance(row, list) or len(row) != 6:
                continue
            try:
                candle = Candle(int(row[0]), *(float(value) for value in row[1:]))
            except (TypeError, ValueError, OverflowError):
                continue
            # Exclude the currently forming bar; never feed partial candles
            # into a completed-candle strategy evaluation.
            seconds = {"minute": 60 * aggregate, "hour": 3600 * aggregate,
                       "day": 86400}[timeframe]
            if candle.timestamp + seconds > (now_seconds if now_seconds is not None else int(time.time())):
                continue
            candles.append(candle)
        candles.sort(key=lambda item: item.timestamp)
        # Deduplicate timestamps defensively.
        return list({c.timestamp: c for c in candles}.values())

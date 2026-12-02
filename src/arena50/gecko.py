"""ARENA 50 GeckoTerminal candle adapter with explicit pool-side selection.

The shared ARENA 100 client defaults to GeckoTerminal's pool base token. A
DexScreener pair can list the opposite token orientation, so ARENA 50 can
request either pool side and compare it with the independent executable quote.
"""
from __future__ import annotations

import json
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request

from arena100.candles import (
    ACCEPT, BASE_URL, Candle, GeckoTerminalClient, GeckoTerminalError,
    gecko_network_for_dex_chain,
)


class Arena50GeckoTerminalClient(GeckoTerminalClient):
    def fetch_pool_ohlcv(
        self,
        chain_id: str,
        pool_address: str,
        timeframe: str = "minute",
        aggregate: int = 15,
        limit: int = 250,
        now_seconds: int | None = None,
        token: str = "base",
    ) -> list[Candle]:
        if token not in ("base", "quote"):
            raise ValueError("GeckoTerminal token side must be 'base' or 'quote'")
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

        params = urlencode({
            "aggregate": str(aggregate),
            "limit": str(limit),
            "currency": "usd",
            "token": token,
            "include_empty_intervals": "false",
        })
        url = f"{BASE_URL}/networks/{network}/pools/{pool_address}/ohlcv/{timeframe}?{params}"
        if self.last_request is not None:
            wait = 6.2 - (self.clock() - self.last_request)
            if wait > 0:
                self.sleeper(wait)
        request = Request(url, headers={"Accept": ACCEPT, "User-Agent": "ARENA50-research/0.1"})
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

        seconds = {"minute": 60 * aggregate, "hour": 3600 * aggregate,
                   "day": 86400}[timeframe]
        now = now_seconds if now_seconds is not None else int(__import__("time").time())
        candles = []
        for row in rows:
            if not isinstance(row, list) or len(row) != 6:
                continue
            try:
                candle = Candle(int(row[0]), *(float(value) for value in row[1:]))
            except (TypeError, ValueError, OverflowError):
                continue
            if candle.timestamp + seconds <= now:
                candles.append(candle)
        candles.sort(key=lambda item: item.timestamp)
        return list({c.timestamp: c for c in candles}.values())

"""Read-only Binance Spot public market-data adapter.

No API key, account access, signing, or order endpoints are used. REST book
quotes are stamped with local receive time because bookTicker has no exchange
event timestamp; this is not an exchange-side freshness guarantee.
"""
from __future__ import annotations

import argparse
import json
import math
import time
from dataclasses import asdict, dataclass
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

BASE_URL = "https://data-api.binance.vision"
STABLE_QUOTES = frozenset({"USDT", "USDC", "FDUSD", "TUSD", "USDP", "DAI", "USDE", "BUSD"})


class BinanceMarketDataError(RuntimeError):
    pass


@dataclass(frozen=True)
class BinanceSymbol:
    symbol: str
    base_asset: str
    quote_asset: str
    status: str


@dataclass(frozen=True)
class BinanceBookTicker:
    symbol: str
    bid_price: float
    bid_quantity: float
    ask_price: float
    ask_quantity: float
    received_at_seconds: int
    update_id: int | None = None

    def __post_init__(self) -> None:
        values = (self.bid_price, self.bid_quantity, self.ask_price, self.ask_quantity)
        if not self.symbol or any(not math.isfinite(v) for v in values):
            raise ValueError("Book ticker identity and finite values are required")
        if min(values) <= 0 or self.ask_price < self.bid_price:
            raise ValueError("Book ticker prices and quantities must be positive and ordered")
        if self.received_at_seconds <= 0:
            raise ValueError("Book ticker receive timestamp must be positive")

    @property
    def mid_price(self) -> float:
        return (self.bid_price + self.ask_price) / 2.0

    @property
    def spread_pct(self) -> float:
        return (self.ask_price - self.bid_price) / self.mid_price * 100.0

    def require_fresh(self, now_seconds: int, max_age_seconds: int = 10) -> None:
        age = now_seconds - self.received_at_seconds
        if age < 0 or age > max_age_seconds:
            raise ValueError("Binance book ticker is future-dated or stale")


@dataclass(frozen=True)
class BinanceOrderBookDepth:
    symbol: str
    bids: tuple[tuple[float, float], ...]
    asks: tuple[tuple[float, float], ...]
    received_at_seconds: int

    def __post_init__(self) -> None:
        if not self.symbol or self.received_at_seconds <= 0 or not self.bids or not self.asks:
            raise ValueError("Order-book identity, timestamp, bids and asks are required")
        for levels in (self.bids, self.asks):
            for price, quantity in levels:
                if not math.isfinite(price) or not math.isfinite(quantity) or price <= 0 or quantity <= 0:
                    raise ValueError("Order-book levels must have finite positive prices and quantities")
        if any(self.bids[i][0] < self.bids[i + 1][0] for i in range(len(self.bids) - 1)):
            raise ValueError("Bid levels must be sorted from highest to lowest")
        if any(self.asks[i][0] > self.asks[i + 1][0] for i in range(len(self.asks) - 1)):
            raise ValueError("Ask levels must be sorted from lowest to highest")

    def require_fresh(self, now_seconds: int, max_age_seconds: int = 10) -> None:
        age = now_seconds - self.received_at_seconds
        if age < 0 or age > max_age_seconds:
            raise ValueError("Binance order book is future-dated or stale")

    def notional_within(self, side: str, reference_price: float, max_distance_pct: float = 0.5) -> float:
        if side not in {"bid", "ask"} or not math.isfinite(reference_price) or reference_price <= 0:
            raise ValueError("A valid order-book side and reference price are required")
        if not math.isfinite(max_distance_pct) or max_distance_pct < 0:
            raise ValueError("Maximum order-book distance must be finite and non-negative")
        levels = self.bids if side == "bid" else self.asks
        boundary = reference_price * (1.0 - max_distance_pct / 100.0) if side == "bid" else reference_price * (1.0 + max_distance_pct / 100.0)
        if side == "bid":
            return sum(price * quantity for price, quantity in levels if price >= boundary)
        return sum(price * quantity for price, quantity in levels if price <= boundary)


@dataclass(frozen=True)
class BinanceCandle:
    open_time_ms: int
    open: float
    high: float
    low: float
    close: float
    volume: float
    close_time_ms: int
    quote_volume: float
    trades: int


class BinanceSpotClient:
    """Small unauthenticated REST client for public Binance Spot market data."""

    def __init__(self, timeout: float = 10.0,
                 opener: Callable[..., Any] | None = None,
                 clock: Callable[[], float] = time.time):
        self.timeout = timeout
        self.opener = opener or urlopen
        self.clock = clock
        self.request_count = 0

    def _get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        url = BASE_URL + path
        if params:
            url += "?" + urlencode(params)
        request = Request(url, headers={"Accept": "application/json",
                                        "User-Agent": "ARENA100-read-only/0.1"})
        try:
            with self.opener(request, timeout=self.timeout) as response:
                status = getattr(response, "status", 200)
                if status != 200:
                    raise BinanceMarketDataError(f"Binance HTTP {status}")
                payload = json.loads(response.read().decode("utf-8"))
        except HTTPError as exc:
            raise BinanceMarketDataError(f"Binance HTTP {exc.code}") from exc
        except (URLError, TimeoutError, OSError, ValueError) as exc:
            raise BinanceMarketDataError(f"Binance request failed: {exc}") from exc
        self.request_count += 1
        return payload

    def server_time_ms(self) -> int:
        payload = self._get("/api/v3/time")
        value = int(payload["serverTime"])
        if value <= 0:
            raise BinanceMarketDataError("Invalid Binance server time")
        return value

    def spot_symbols(self, stable_quotes_only: bool = True) -> list[BinanceSymbol]:
        payload = self._get("/api/v3/exchangeInfo")
        rows = payload.get("symbols", []) if isinstance(payload, dict) else []
        result = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            if row.get("status") != "TRADING" or row.get("isSpotTradingAllowed") is not True:
                continue
            base, quote = str(row.get("baseAsset") or ""), str(row.get("quoteAsset") or "")
            symbol = str(row.get("symbol") or "")
            if not symbol or not base or not quote:
                continue
            if stable_quotes_only and quote not in STABLE_QUOTES:
                continue
            result.append(BinanceSymbol(symbol, base, quote, "TRADING"))
        return sorted(result, key=lambda item: item.symbol)

    def book_ticker(self, symbol: str) -> BinanceBookTicker:
        symbol = symbol.upper().strip()
        if not symbol or not symbol.isalnum():
            raise ValueError("A valid Binance symbol is required")
        payload = self._get("/api/v3/ticker/bookTicker", {"symbol": symbol})
        if not isinstance(payload, dict) or payload.get("symbol") != symbol:
            raise BinanceMarketDataError("Binance returned a different or invalid symbol")
        try:
            return BinanceBookTicker(
                symbol=symbol,
                bid_price=float(payload["bidPrice"]),
                bid_quantity=float(payload["bidQty"]),
                ask_price=float(payload["askPrice"]),
                ask_quantity=float(payload["askQty"]),
                received_at_seconds=int(self.clock()),
                update_id=int(payload["lastUpdateId"]) if payload.get("lastUpdateId") is not None else None,
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise BinanceMarketDataError(f"Invalid Binance book ticker: {exc}") from exc

    def order_book_depth(self, symbol: str, limit: int = 100) -> BinanceOrderBookDepth:
        symbol = symbol.upper().strip()
        if not symbol or not symbol.isalnum():
            raise ValueError("A valid Binance symbol is required")
        if not 5 <= limit <= 1000:
            raise ValueError("Order-book depth limit must be between 5 and 1000")
        payload = self._get("/api/v3/depth", {"symbol": symbol, "limit": limit})
        if not isinstance(payload, dict):
            raise BinanceMarketDataError("Invalid Binance order-book response")
        try:
            def parse_levels(raw: Any) -> tuple[tuple[float, float], ...]:
                if not isinstance(raw, list) or not raw:
                    raise ValueError("Order-book side is empty or malformed")
                levels = []
                for row in raw:
                    if not isinstance(row, list) or len(row) != 2:
                        raise ValueError("Malformed order-book level")
                    levels.append((float(row[0]), float(row[1])))
                return tuple(levels)

            return BinanceOrderBookDepth(
                symbol=symbol,
                bids=parse_levels(payload["bids"]),
                asks=parse_levels(payload["asks"]),
                received_at_seconds=int(self.clock()),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise BinanceMarketDataError(f"Invalid Binance order-book values: {exc}") from exc

    def klines(self, symbol: str, interval: str = "15m",
               limit: int = 300, now_ms: int | None = None) -> list[BinanceCandle]:
        symbol = symbol.upper().strip()
        if not symbol or not symbol.isalnum():
            raise ValueError("A valid Binance symbol is required")
        if interval not in {"1m", "3m", "5m", "15m", "30m", "1h", "2h", "4h", "6h", "8h", "12h", "1d"}:
            raise ValueError("Unsupported Binance candle interval")
        if not 1 <= limit <= 1000:
            raise ValueError("Kline limit must be between 1 and 1000")
        payload = self._get("/api/v3/klines", {"symbol": symbol, "interval": interval, "limit": limit})
        if not isinstance(payload, list):
            raise BinanceMarketDataError("Invalid Binance kline response")
        current_ms = int(self.clock() * 1000) if now_ms is None else now_ms
        candles = []
        for row in payload:
            if not isinstance(row, list) or len(row) < 9:
                raise BinanceMarketDataError("Malformed Binance kline row")
            try:
                candle = BinanceCandle(
                    open_time_ms=int(row[0]), open=float(row[1]), high=float(row[2]),
                    low=float(row[3]), close=float(row[4]), volume=float(row[5]),
                    close_time_ms=int(row[6]), quote_volume=float(row[7]), trades=int(row[8]),
                )
            except (TypeError, ValueError) as exc:
                raise BinanceMarketDataError(f"Invalid Binance kline values: {exc}") from exc
            values = (candle.open, candle.high, candle.low, candle.close,
                      candle.volume, candle.quote_volume)
            if any(not math.isfinite(v) or v < 0 for v in values):
                raise BinanceMarketDataError("Kline contains invalid numeric values")
            if min(candle.open, candle.high, candle.low, candle.close) <= 0:
                raise BinanceMarketDataError("Kline OHLC prices must be positive")
            if candle.high < max(candle.open, candle.close, candle.low) or candle.low > min(candle.open, candle.close, candle.high):
                raise BinanceMarketDataError("Kline OHLC range is inconsistent")
            # Binance's close time is inclusive. Never expose a still-forming bar.
            if candle.close_time_ms < current_ms:
                candles.append(candle)
        return candles


def main() -> None:
    parser = argparse.ArgumentParser(description="Read-only Binance Spot live-data smoke check")
    parser.add_argument("--symbol", default="BTCUSDT")
    parser.add_argument("--interval", default="15m")
    args = parser.parse_args()
    client = BinanceSpotClient()
    server_ms = client.server_time_ms()
    ticker = client.book_ticker(args.symbol)
    ticker.require_fresh(int(time.time()), max_age_seconds=10)
    candles = client.klines(args.symbol, args.interval, limit=5, now_ms=server_ms)
    if len(candles) < 2:
        raise SystemExit("FAIL: fewer than two completed candles returned")
    print(json.dumps({
        "status": "PASS",
        "provider": "binance_spot_public_market_data",
        "symbol": ticker.symbol,
        "server_time_ms": server_ms,
        "book_received_at_seconds": ticker.received_at_seconds,
        "bid": ticker.bid_price,
        "ask": ticker.ask_price,
        "spread_pct": ticker.spread_pct,
        "completed_candles": len(candles),
        "latest_completed_candle": asdict(candles[-1]),
        "requests": client.request_count,
        "trading": False,
        "paper_round_started": False,
    }, sort_keys=True), flush=True)


if __name__ == "__main__":
    main()

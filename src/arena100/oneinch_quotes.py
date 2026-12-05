"""1inch executable quote adapter for supported EVM networks.

This module only requests quotes. It never signs, broadcasts, or executes a
transaction. It intentionally supports USDC-quoted pairs only so the requested
USD notional can be converted using USDC's documented six decimals.
"""
from __future__ import annotations

import json
import os
import time
from decimal import Decimal, InvalidOperation
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from .quote_validation import ExecutableQuote, require_market_quote

BASE_URL = "https://api.1inch.com"
ONEINCH_CHAIN_IDS = {
    "ethereum": 1, "eth": 1,
    "base": 8453,
    "bsc": 56,
    "polygon": 137, "polygon_pos": 137,
    "arbitrum": 42161,
    "optimism": 10,
    "avalanche": 43114, "avax": 43114,
    "cronos": 25,
    "gnosis": 100,
    "zksync": 324,
    "linea": 59144,
    "sonic": 146,
    "unichain": 130,
    "monad": 143,
    "hyperevm": 999,
    "robinhood": 4663, "robinhood_chain": 4663,
    "arc": 5042,
}
USDC_DECIMALS = 6


class OneInchQuoteError(RuntimeError):
    """Raised when 1inch cannot provide a valid executable quote."""


def oneinch_chain_id(dex_chain_id: str) -> int:
    try:
        return ONEINCH_CHAIN_IDS[dex_chain_id.lower()]
    except KeyError as exc:
        raise ValueError(
            f"1inch Classic Swap has no configured chain mapping for {dex_chain_id}"
        ) from exc


class OneInchQuoteProvider:
    """Two-sided, exact-notional quote adapter using 1inch Classic Swap API."""

    def __init__(
        self,
        api_key: str | None = None,
        opener: Callable[..., Any] | None = None,
        clock: Callable[[], float] = time.time,
        sleeper: Callable[[float], None] = time.sleep,
        timeout: float = 15.0,
        min_request_interval: float = 1.05,
    ):
        raw_api_key = api_key if api_key is not None else os.environ.get("ONEINCH_API_KEY", "")
        # GitHub Actions secrets can accidentally contain a copied trailing newline.
        # Remove surrounding whitespace, but reject embedded control characters.
        self.api_key = raw_api_key.strip()
        if not self.api_key:
            raise ValueError("ONEINCH_API_KEY is required for live executable quotes")
        if any(ord(char) < 32 or ord(char) == 127 for char in self.api_key):
            raise ValueError("ONEINCH_API_KEY contains an invalid control character")
        self.opener = opener or urlopen
        self.clock = clock
        self.sleeper = sleeper
        self.timeout = timeout
        self.min_request_interval = min_request_interval
        self.last_request: float | None = None
        self.request_count = 0

    def _get_quote(
        self, chain: int, src: str, dst: str, amount: str,
        route_options: dict[str, int] | None = None,
    ) -> dict[str, Any]:
        if self.last_request is not None:
            delay = self.min_request_interval - (self.clock() - self.last_request)
            if delay > 0:
                self.sleeper(delay)
        options = route_options or {}
        allowed_options = {"complexityLevel", "parts", "mainRouteParts"}
        if any(key not in allowed_options for key in options):
            raise ValueError("Unsupported 1inch route diagnostic option")
        if any(
            isinstance(value, bool) or not isinstance(value, int) or value < 1
            for value in options.values()
        ):
            raise ValueError("1inch route diagnostic options must be positive integers")
        params = urlencode({
            "src": src, "dst": dst, "amount": amount,
            "includeTokensInfo": "true", "includeProtocols": "true",
            "includeGas": "true",
            **{key: str(value) for key, value in options.items()},
        })
        url = f"{BASE_URL}/swap/v6.1/{chain}/quote?{params}"
        request = Request(url, headers={
            "Authorization": f"Bearer {self.api_key}",
            "Accept": "application/json",
            "User-Agent": "ARENA100-research/0.1",
        })
        try:
            with self.opener(request, timeout=self.timeout) as response:
                status = getattr(response, "status", 200)
                if status != 200:
                    raise OneInchQuoteError(f"1inch HTTP {status}")
                payload = json.loads(response.read().decode("utf-8"))
        except HTTPError as exc:
            raise OneInchQuoteError(f"1inch HTTP {exc.code}") from exc
        except (URLError, TimeoutError, OSError, ValueError) as exc:
            raise OneInchQuoteError(f"1inch quote request failed: {exc}") from exc
        if not isinstance(payload, dict):
            raise OneInchQuoteError("1inch returned a malformed quote")
        self.last_request = self.clock()
        self.request_count += 1
        return payload

    @staticmethod
    def _token_info(payload: dict[str, Any], key: str, expected_address: str) -> tuple[int, str]:
        token = payload.get(key)
        if not isinstance(token, dict):
            raise OneInchQuoteError(f"1inch quote omitted {key}")
        address = str(token.get("address", ""))
        if address.lower() != expected_address.lower():
            raise OneInchQuoteError(f"1inch returned an unexpected {key} address")
        try:
            decimals = int(token["decimals"])
        except (KeyError, TypeError, ValueError) as exc:
            raise OneInchQuoteError(f"1inch returned invalid {key} decimals") from exc
        if not 0 <= decimals <= 36:
            raise OneInchQuoteError(f"1inch returned out-of-range {key} decimals")
        return decimals, address

    @staticmethod
    def _raw_amount(value: Decimal, decimals: int) -> str:
        scaled = value * (Decimal(10) ** decimals)
        integral = scaled.to_integral_value()
        if scaled != integral or integral <= 0:
            raise ValueError("Requested quote amount cannot be represented in token units")
        return str(int(integral))

    @staticmethod
    def _positive_decimal(value: Any, label: str) -> Decimal:
        try:
            result = Decimal(str(value))
        except (InvalidOperation, TypeError, ValueError) as exc:
            raise OneInchQuoteError(f"1inch returned invalid {label}") from exc
        if not result.is_finite() or result <= 0:
            raise OneInchQuoteError(f"1inch returned non-positive {label}")
        return result

    def fetch_executable_quote(
        self,
        market_id: str,
        chain_id: str,
        base_address: str,
        quote_address: str,
        base_symbol: str,
        quote_symbol: str,
        notional_usd: float,
        route_options: dict[str, int] | None = None,
    ) -> ExecutableQuote:
        if quote_symbol.upper() != "USDC":
            raise ValueError("1inch adapter currently requires a USDC-quoted market")
        if notional_usd <= 0:
            raise ValueError("Quote notional must be positive")
        chain = oneinch_chain_id(chain_id)
        notional = Decimal(str(notional_usd))
        stable_raw = self._raw_amount(notional, USDC_DECIMALS)

        # Ask: spend the requested USDC notional to acquire the base token.
        ask = self._get_quote(
            chain, quote_address, base_address, stable_raw, route_options
        )
        base_decimals, _ = self._token_info(ask, "dstToken", base_address)
        ask_usdc_decimals, _ = self._token_info(ask, "srcToken", quote_address)
        if ask_usdc_decimals != USDC_DECIMALS:
            raise OneInchQuoteError("USDC source decimals must be six")
        base_raw = str(ask.get("dstAmount", ""))
        base_units = self._positive_decimal(base_raw, "ask output")
        base_quantity = base_units / (Decimal(10) ** base_decimals)
        if base_quantity <= 0:
            raise OneInchQuoteError("1inch ask quote returned zero base quantity")

        # Bid: sell exactly the same base-token quantity back into USDC.
        bid = self._get_quote(
            chain, base_address, quote_address, base_raw, route_options
        )
        # A two-sided quote is not complete until the bid response arrives.
        # Timestamping before both sequential API calls can make a perfectly
        # fresh response appear stale when either request is slow.
        observed_at = int(self.clock())
        bid_base_decimals, _ = self._token_info(bid, "srcToken", base_address)
        bid_usdc_decimals, _ = self._token_info(bid, "dstToken", quote_address)
        if bid_base_decimals != base_decimals or bid_usdc_decimals != USDC_DECIMALS:
            raise OneInchQuoteError("1inch returned inconsistent token decimals")
        bid_usdc_raw = self._positive_decimal(bid.get("dstAmount"), "bid output")
        bid_usdc = bid_usdc_raw / (Decimal(10) ** USDC_DECIMALS)

        ask_price = float(notional / base_quantity)
        bid_price = float(bid_usdc / base_quantity)
        try:
            return ExecutableQuote(
                market_id=market_id,
                chain_id=chain_id,
                base_address=base_address,
                quote_address=quote_address,
                base_symbol=base_symbol,
                quote_symbol=quote_symbol,
                bid_price=bid_price,
                ask_price=ask_price,
                notional_usd=float(notional),
                observed_at_seconds=observed_at,
                provider="1inch Classic Swap v6.1",
            )
        except ValueError as exc:
            raise OneInchQuoteError(f"1inch returned an invalid two-sided market: {exc}") from exc



def quote_pair(
    provider: OneInchQuoteProvider,
    pair: Any,
    notional_usd: float,
    now_seconds: int,
) -> ExecutableQuote:
    """Quote the token pair through 1inch's aggregate route, not a specific pool.

    1inch does not prove that the named DexScreener pool supplied the quote.
    Keep the pool as discovery metadata and identify the quote by chain/tokens.
    """
    market_id = (
        f"1inch-route:{pair.chain_id}:"
        f"{pair.base_address.lower()}:{pair.quote_address.lower()}"
    )
    return require_market_quote(
        provider=provider,
        market_id=market_id,
        base_symbol=pair.base_symbol,
        quote_symbol=pair.quote_symbol,
        notional_usd=notional_usd,
        chain_id=pair.chain_id,
        base_address=pair.base_address,
        quote_address=pair.quote_address,
        now_seconds=now_seconds,
        max_age_seconds=30,
    )

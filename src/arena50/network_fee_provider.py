"""Read-only 1inch gas and native-token USD inputs for ARENA 50.

Prices are accepted only when a same-chain verified USDC anchor resolves to
approximately $1. No signing, transaction submission, or exchange orders.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
import json
import time
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from arena100.oneinch_quotes import BASE_URL, oneinch_chain_id
from .network_fees import NetworkFeeEstimateError, estimate_quote_side_fee_usd

NATIVE_TOKEN_SENTINEL = "0xeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee"
WEI_PER_NATIVE = Decimal("1000000000000000000")
CACHE_SECONDS = 20


class NetworkFeeProviderError(RuntimeError):
    """Network gas or native-token USD inputs are unavailable or invalid."""


@dataclass(frozen=True)
class NetworkFeeInputs:
    chain_id: int
    gas_price_wei: Decimal
    native_token_usd: Decimal
    observed_at_seconds: int
    source: str = "1inch Gas Price v1.6 + Spot Price v1.1 native-wei ratio"


def _decimal(value: Any, label: str) -> Decimal:
    try:
        result = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise NetworkFeeProviderError(f"Invalid {label}") from exc
    if not result.is_finite() or result <= 0:
        raise NetworkFeeProviderError(f"{label} must be finite and positive")
    return result


def _gas_price_wei(payload: Any) -> Decimal:
    if not isinstance(payload, dict):
        raise NetworkFeeProviderError("1inch gas-price response is malformed")
    # Use the documented high-priority max fee as a conservative paper estimate.
    for tier in ("high", "medium", "low"):
        row = payload.get(tier)
        if isinstance(row, dict) and row.get("maxFeePerGas") is not None:
            return _decimal(row["maxFeePerGas"], "EIP-1559 maxFeePerGas")
    # Legacy chains expose fast/standard/instant prices directly in wei per gas.
    for tier in ("fast", "standard", "instant"):
        if payload.get(tier) is not None:
            return _decimal(payload[tier], f"legacy {tier} gas price")
    raise NetworkFeeProviderError("1inch gas-price response has no supported EVM fee field")


def _usd_price_from_spot_response(
    payload: Any, native_address: str, usdc_address: str,
) -> Decimal:
    """Derive native-token USD from 1inch's documented native-wei spot prices.

    Spot Price v1.1 returns token prices denominated in native Wei when no
    currency override is supplied. The native-token sentinel must therefore
    equal 1e18, while the verified USD-pegged USDC value is native-token Wei
    per USDC. One USDC is treated as $1 only because the caller resolves a
    1inch-token-verified PEG:USD USDC contract.
    """
    if not isinstance(payload, dict):
        raise NetworkFeeProviderError("1inch native-wei spot-price response is malformed")
    normalized = {str(key).lower(): value for key, value in payload.items()}
    native_raw = normalized.get(native_address.lower())
    usdc_raw = normalized.get(usdc_address.lower())
    if native_raw is None or usdc_raw is None:
        raise NetworkFeeProviderError("1inch spot-price response omitted native token or USDC")
    native_value = _decimal(native_raw, "native-token spot value")
    usdc_value = _decimal(usdc_raw, "USDC native-wei spot value")
    if native_value != WEI_PER_NATIVE:
        raise NetworkFeeProviderError(
            "1inch native-token sentinel is not exactly 1e18 native Wei"
        )
    usdc_native_units = usdc_value / WEI_PER_NATIVE
    if not Decimal("0.0000000001") <= usdc_native_units <= Decimal("1000"):
        raise NetworkFeeProviderError(
            "Verified USDC/native spot ratio is outside conservative sanity bounds"
        )
    native_usd = Decimal(1) / usdc_native_units
    if not Decimal("0.001") <= native_usd <= Decimal("10000000"):
        raise NetworkFeeProviderError("Native-token USD price is outside sanity bounds")
    return native_usd



class OneInchNetworkFeeProvider:
    """Fetch/cache current EVM gas and native USD prices; fail closed on gaps."""

    def __init__(
        self,
        api_key: str,
        *,
        opener: Callable[..., Any] | None = None,
        clock: Callable[[], float] = time.time,
        sleeper: Callable[[float], None] = time.sleep,
        timeout: float = 15.0,
        min_request_interval: float = 1.05,
        cache_seconds: int = CACHE_SECONDS,
        request_owner: Any | None = None,
    ):
        self.api_key = str(api_key).strip()
        if not self.api_key or any(ord(c) < 32 or ord(c) == 127 for c in self.api_key):
            raise ValueError("A valid 1inch API key is required")
        self.opener = opener or urlopen
        self.clock = clock
        self.sleeper = sleeper
        self.timeout = timeout
        self.min_request_interval = min_request_interval
        self.cache_seconds = cache_seconds
        self.request_owner = request_owner
        self.last_request: float | None = None
        self.cache: dict[tuple[int, str], NetworkFeeInputs] = {}

    def _request_json(self, url: str, *, body: dict[str, Any] | None = None) -> Any:
        previous_request = getattr(self.request_owner, "last_request", self.last_request)
        if previous_request is not None:
            delay = self.min_request_interval - (self.clock() - previous_request)
            if delay > 0:
                self.sleeper(delay)
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Accept": "application/json",
            "User-Agent": "ARENA50-paper-research/0.1",
        }
        data = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode("utf-8")
        request = Request(url, data=data, headers=headers)
        try:
            with self.opener(request, timeout=self.timeout) as response:
                if getattr(response, "status", 200) != 200:
                    raise NetworkFeeProviderError("1inch network-fee API returned non-200 status")
                result = json.loads(response.read().decode("utf-8"))
        except HTTPError as exc:
            raise NetworkFeeProviderError(f"1inch network-fee API HTTP {exc.code}") from exc
        except (URLError, TimeoutError, OSError, ValueError) as exc:
            if isinstance(exc, NetworkFeeProviderError):
                raise
            raise NetworkFeeProviderError(f"1inch network-fee API request failed: {exc}") from exc
        self.last_request = self.clock()
        if self.request_owner is not None:
            self.request_owner.last_request = self.last_request
        return result

    def get_inputs(self, chain: str | int, verified_usdc_address: str) -> NetworkFeeInputs:
        chain_id = oneinch_chain_id(str(chain)) if not str(chain).isdigit() else int(chain)
        if not verified_usdc_address or not str(verified_usdc_address).startswith("0x"):
            raise NetworkFeeProviderError("Verified USDC contract address is required")
        key = (chain_id, str(verified_usdc_address).lower())
        now = int(self.clock())
        cached = self.cache.get(key)
        if cached is not None and 0 <= now - cached.observed_at_seconds <= self.cache_seconds:
            return cached
        gas_payload = self._request_json(f"{BASE_URL}/gas-price/v1.6/{chain_id}")
        gas_price = _gas_price_wei(gas_payload)
        spot_payload = self._request_json(
            f"{BASE_URL}/price/v1.1/{chain_id}",
            body={"tokens": [NATIVE_TOKEN_SENTINEL, verified_usdc_address]},
        )
        native_usd = _usd_price_from_spot_response(
            spot_payload, NATIVE_TOKEN_SENTINEL, verified_usdc_address,
        )
        observed = int(self.clock())
        inputs = NetworkFeeInputs(
            chain_id=chain_id,
            gas_price_wei=gas_price,
            native_token_usd=native_usd,
            observed_at_seconds=observed,
        )
        self.cache[key] = inputs
        return inputs

    def fee_for_quote(
        self, quote: Any, side: str, inputs: NetworkFeeInputs, now_seconds: int,
    ) -> Decimal:
        try:
            quote_chain = (int(quote.chain_id) if str(quote.chain_id).isdigit()
                           else oneinch_chain_id(str(quote.chain_id)))
            if quote_chain != inputs.chain_id:
                raise NetworkFeeProviderError("Gas-price chain does not match executable quote")
            return estimate_quote_side_fee_usd(
                quote, side, inputs.gas_price_wei, inputs.native_token_usd,
                inputs.observed_at_seconds, now_seconds,
            )
        except (NetworkFeeEstimateError, TypeError, ValueError) as exc:
            raise NetworkFeeProviderError(str(exc)) from exc

"""Strict USD network-fee estimates for ARENA 50 paper accounting.

This module does not fetch prices or execute transactions. Callers must supply
fresh, independently validated gas-price (wei/gas) and native-token USD inputs.
Missing or stale inputs raise; they are never silently treated as zero.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation, ROUND_UP
from typing import Any

WEI_PER_NATIVE = Decimal("1000000000000000000")
MAX_PRICE_AGE_SECONDS = 20


class NetworkFeeEstimateError(ValueError):
    """A route or price input cannot support a trustworthy gas estimate."""


def _positive_decimal(value: Any, label: str) -> Decimal:
    try:
        number = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise NetworkFeeEstimateError(f"Invalid {label}") from exc
    if not number.is_finite() or number <= 0:
        raise NetworkFeeEstimateError(f"{label} must be finite and positive")
    return number


def estimate_network_fee_usd(
    gas_units: Any,
    gas_price_wei: Any,
    native_token_usd: Any,
    price_observed_at: int,
    now_seconds: int,
    max_age_seconds: int = MAX_PRICE_AGE_SECONDS,
) -> Decimal:
    """Return gas_units * wei_per_gas / 1e18 * native_token_USD."""
    units = _positive_decimal(gas_units, "route gas units")
    wei_per_gas = _positive_decimal(gas_price_wei, "gas price in wei per gas")
    native_usd = _positive_decimal(native_token_usd, "native-token USD price")
    if not isinstance(price_observed_at, int) or not isinstance(now_seconds, int):
        raise NetworkFeeEstimateError("Price timestamps must be integer seconds")
    if max_age_seconds < 0:
        raise NetworkFeeEstimateError("Maximum price age cannot be negative")
    age = now_seconds - price_observed_at
    if age < 0:
        raise NetworkFeeEstimateError("Native-token USD price timestamp is in the future")
    if age > max_age_seconds:
        raise NetworkFeeEstimateError("Native-token USD price is stale")
    return (units * wei_per_gas / WEI_PER_NATIVE * native_usd).quantize(
        Decimal("0.00000001"), rounding=ROUND_UP
    )


def estimate_quote_side_fee_usd(
    quote: Any,
    side: str,
    gas_price_wei: Any,
    native_token_usd: Any,
    price_observed_at: int,
    now_seconds: int,
    max_age_seconds: int = MAX_PRICE_AGE_SECONDS,
) -> Decimal:
    """Estimate one side's route fee: ask for BUY, bid for SELL."""
    if side not in {"buy", "sell"}:
        raise NetworkFeeEstimateError("Side must be 'buy' or 'sell'")
    diagnostics = getattr(quote, "route_diagnostics", None)
    if not isinstance(diagnostics, dict):
        raise NetworkFeeEstimateError("Executable quote has no route diagnostics")
    route = diagnostics.get("ask" if side == "buy" else "bid")
    if not isinstance(route, dict) or "gas" not in route:
        raise NetworkFeeEstimateError(f"Executable quote has no {side} route gas estimate")
    return estimate_network_fee_usd(
        route["gas"], gas_price_wei, native_token_usd,
        price_observed_at, now_seconds, max_age_seconds,
    )

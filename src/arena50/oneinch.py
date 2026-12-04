"""ARENA 50 stable-quote adapter, isolated from the ARENA 100 engine."""
from __future__ import annotations

import json
from urllib.parse import urlencode
from urllib.error import HTTPError, URLError
from urllib.request import Request

from arena100.oneinch_quotes import (
    BASE_URL,
    OneInchQuoteError,
    OneInchQuoteProvider,
    oneinch_chain_id,
)
from arena100.quote_validation import ExecutableQuote


USD_PEGGED_QUOTE_SYMBOLS = (
    "BUSD", "DAI", "FDUSD", "PYUSD", "TUSD", "USDC",
    "USDE", "USDP", "USDS", "USDT", "USD1",
)


class Arena50OneInchQuoteProvider(OneInchQuoteProvider):
    """Two-sided route quotes for verified USD-pegged USDC/USDT markets.

    Stable-token decimals and PEG:USD tags come from 1inch Token API metadata;
    the adapter never assumes USDT uses six decimals.
    """

    SUPPORTED_STABLE_QUOTES = frozenset(USD_PEGGED_QUOTE_SYMBOLS)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._stable_metadata: dict[tuple[int, str], tuple[int, str]] = {}
        self._usdc_token_cache: dict[int, dict[str, object]] = {}

    def get_usdc_token(self, dex_chain_id: str) -> dict[str, object]:
        """Resolve a trusted USDC token address on a supported chain."""
        chain = oneinch_chain_id(dex_chain_id)
        cached = self._usdc_token_cache.get(chain)
        if cached is not None:
            return dict(cached)

        if self.last_request is not None:
            delay = self.min_request_interval - (self.clock() - self.last_request)
            if delay > 0:
                self.sleeper(delay)
        query = urlencode({"query": "USDC", "limit": "50"})
        url = f"{BASE_URL}/token/v1.7/{chain}/search?{query}"
        request = Request(url, headers={
            "Authorization": f"Bearer {self.api_key}",
            "Accept": "application/json",
            "User-Agent": "ARENA50-paper-research/0.1",
        })
        try:
            with self.opener(request, timeout=self.timeout) as response:
                status = getattr(response, "status", 200)
                if status != 200:
                    raise OneInchQuoteError(f"1inch Token API HTTP {status}")
                payload = json.loads(response.read().decode("utf-8"))
        except HTTPError as exc:
            raise OneInchQuoteError(f"1inch Token API HTTP {exc.code}") from exc
        except (URLError, TimeoutError, OSError, ValueError) as exc:
            raise OneInchQuoteError(f"1inch Token API request failed: {exc}") from exc
        self.last_request = self.clock()
        self.request_count += 1

        if not isinstance(payload, list):
            raise OneInchQuoteError("1inch Token API returned malformed USDC search results")
        candidates = []
        for row in payload:
            if not isinstance(row, dict) or str(row.get("symbol", "")).upper() != "USDC":
                continue
            address = str(row.get("address", ""))
            try:
                decimals = int(row["decimals"])
            except (KeyError, TypeError, ValueError):
                continue
            tags = row.get("tags", [])
            tag_values = {
                str(tag.get("value", "") if isinstance(tag, dict) else tag).upper()
                for tag in tags
            } if isinstance(tags, list) else set()
            if (
                not address or not 0 <= decimals <= 36
                or "PEG:USD" not in tag_values
                or row.get("blacklisted") is True
                or row.get("tradingRestricted") is True
                or row.get("isFoT") is True
            ):
                continue
            try:
                rating = float(row.get("rating", 0) or 0)
            except (TypeError, ValueError):
                rating = 0.0
            candidates.append((rating, address.lower(), address, decimals))
        if not candidates:
            raise OneInchQuoteError(
                f"1inch has no unrestricted, USD-pegged USDC token route on chain {dex_chain_id}"
            )
        candidates.sort(key=lambda item: (-item[0], item[1]))
        _, _, address, decimals = candidates[0]
        self._stable_metadata[(chain, address.lower())] = (decimals, "USDC")
        token = {"address": address, "symbol": "USDC", "decimals": decimals}
        self._usdc_token_cache[chain] = token
        return dict(token)

    def _stable_quote_metadata(
        self, chain: int, address: str, expected_symbol: str
    ) -> tuple[int, str]:
        key = (chain, address.lower())
        cached = self._stable_metadata.get(key)
        if cached is not None:
            if cached[1] != expected_symbol.upper():
                raise OneInchQuoteError("Cached stable quote symbol does not match market")
            return cached

        if self.last_request is not None:
            delay = self.min_request_interval - (self.clock() - self.last_request)
            if delay > 0:
                self.sleeper(delay)
        url = f"{BASE_URL}/token/v1.7/{chain}/custom/{address}"
        request = Request(url, headers={
            "Authorization": f"Bearer {self.api_key}",
            "Accept": "application/json",
            "User-Agent": "ARENA50-paper-research/0.1",
        })
        try:
            with self.opener(request, timeout=self.timeout) as response:
                status = getattr(response, "status", 200)
                if status != 200:
                    raise OneInchQuoteError(f"1inch Token API HTTP {status}")
                payload = json.loads(response.read().decode("utf-8"))
        except HTTPError as exc:
            raise OneInchQuoteError(f"1inch Token API HTTP {exc.code}") from exc
        except (URLError, TimeoutError, OSError, ValueError) as exc:
            raise OneInchQuoteError(f"1inch Token API request failed: {exc}") from exc
        self.last_request = self.clock()
        self.request_count += 1

        if not isinstance(payload, dict):
            raise OneInchQuoteError("1inch Token API returned malformed metadata")
        if str(payload.get("address", "")).lower() != address.lower():
            raise OneInchQuoteError("1inch Token API returned a different stable token")
        symbol = str(payload.get("symbol", "")).upper()
        if symbol != expected_symbol.upper():
            raise OneInchQuoteError("1inch stable token symbol does not match DexScreener")
        try:
            decimals = int(payload["decimals"])
        except (KeyError, TypeError, ValueError) as exc:
            raise OneInchQuoteError("1inch stable token decimals are invalid") from exc
        if not 0 <= decimals <= 36:
            raise OneInchQuoteError("1inch stable token decimals are out of range")
        if payload.get("blacklisted") is True or payload.get("tradingRestricted") is True:
            raise OneInchQuoteError("1inch marks the stable quote token as unavailable")
        if payload.get("isFoT") is True:
            raise OneInchQuoteError("Fee-on-transfer stable quote tokens are unsupported")
        tags = payload.get("tags", [])
        values = {
            str(tag.get("value", "") if isinstance(tag, dict) else tag).upper()
            for tag in tags
        } if isinstance(tags, list) else set()
        if "PEG:USD" not in values:
            raise OneInchQuoteError("1inch does not verify this token as USD-pegged")
        result = (decimals, symbol)
        self._stable_metadata[key] = result
        return result

    @staticmethod
    def _route_diagnostics(payload: dict[str, object]) -> dict[str, object]:
        """Keep compact, non-executable route metadata for audit reports."""
        protocols: list[dict[str, object]] = []
        raw_protocols = payload.get("protocols", [])

        def collect(value: object) -> None:
            if isinstance(value, list):
                for item in value:
                    collect(item)
            elif isinstance(value, dict):
                name = value.get("name")
                if name is not None:
                    item: dict[str, object] = {"name": str(name)}
                    if isinstance(value.get("part"), (int, float, str)):
                        item["part"] = value["part"]
                    protocols.append(item)
                for key in ("hops", "protocols"):
                    nested = value.get(key)
                    if isinstance(nested, (list, dict)):
                        collect(nested)

        collect(raw_protocols)
        result: dict[str, object] = {
            "protocols": protocols,
            "protocol_entry_count": len(protocols),
        }
        for source_key, output_key in (
            ("gas", "gas"),
            ("estimatedGas", "estimated_gas"),
            ("gasPrice", "gas_price"),
        ):
            value = payload.get(source_key)
            if isinstance(value, (int, float, str)):
                result[output_key] = value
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
        *,
        route_options: dict[str, int] | None = None,
    ) -> ExecutableQuote:
        stable_symbol = quote_symbol.upper()
        if stable_symbol not in self.SUPPORTED_STABLE_QUOTES:
            raise ValueError("ARENA 50 requires a verified USD-pegged stable quote market")
        if notional_usd <= 0:
            raise ValueError("Quote notional must be positive")
        chain = oneinch_chain_id(chain_id)
        quote_decimals, _ = self._stable_quote_metadata(
            chain, quote_address, stable_symbol
        )
        from decimal import Decimal
        raw_quote_amount = self._raw_amount(Decimal(str(notional_usd)), quote_decimals)

        ask = self._get_quote(
            chain, quote_address, base_address, raw_quote_amount,
            route_options=route_options,
        )
        base_decimals, _ = self._token_info(ask, "dstToken", base_address)
        ask_quote_decimals, _ = self._token_info(ask, "srcToken", quote_address)
        if ask_quote_decimals != quote_decimals:
            raise OneInchQuoteError("1inch ask quote decimals differ from verified stable metadata")
        base_raw = str(ask.get("dstAmount", ""))
        base_units = self._positive_decimal(base_raw, "ask output")
        base_quantity = base_units / (Decimal(10) ** base_decimals)
        if base_quantity <= 0:
            raise OneInchQuoteError("1inch ask quote returned zero base quantity")

        bid = self._get_quote(
            chain, base_address, quote_address, base_raw,
            route_options=route_options,
        )
        observed_at = int(self.clock())
        bid_base_decimals, _ = self._token_info(bid, "srcToken", base_address)
        bid_quote_decimals, _ = self._token_info(bid, "dstToken", quote_address)
        if bid_base_decimals != base_decimals or bid_quote_decimals != quote_decimals:
            raise OneInchQuoteError("1inch bid quote decimals differ from verified token metadata")
        bid_quote_raw = self._positive_decimal(bid.get("dstAmount"), "bid output")
        bid_quote_units = bid_quote_raw / (Decimal(10) ** quote_decimals)

        ask_price = float(Decimal(str(notional_usd)) / base_quantity)
        bid_price = float(bid_quote_units / base_quantity)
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
                notional_usd=float(notional_usd),
                observed_at_seconds=observed_at,
                provider="1inch Classic Swap v6.1 (verified stable quote)",
                route_diagnostics={
                    "ask": self._route_diagnostics(ask),
                    "bid": self._route_diagnostics(bid),
                },
            )
        except ValueError as exc:
            raise OneInchQuoteError(f"1inch returned an invalid two-sided market: {exc}") from exc

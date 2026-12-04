import json
import unittest
from decimal import Decimal
from urllib.parse import urlparse

from arena50.network_fee_provider import (
    NATIVE_TOKEN_SENTINEL,
    NetworkFeeProviderError,
    OneInchNetworkFeeProvider,
    _gas_price_wei,
    _usd_price_from_spot_response,
)

USDC = "0x2222222222222222222222222222222222222222"


class FakeResponse:
    status = 200
    def __init__(self, payload):
        self.payload = payload
    def __enter__(self):
        return self
    def __exit__(self, *args):
        return False
    def read(self):
        return json.dumps(self.payload).encode()


class FakeOpener:
    def __init__(self, gas=None, spot=None):
        self.gas = gas or {"medium": {"maxFeePerGas": "20000000000"}}
        self.spot = spot or {
            NATIVE_TOKEN_SENTINEL: "1000000000000000000",
            USDC: "333333333333333",
        }
        self.calls = []
    def __call__(self, request, timeout=15):
        self.calls.append(request)
        if "/gas-price/" in request.full_url:
            return FakeResponse(self.gas)
        return FakeResponse(self.spot)


class NetworkFeeProviderTests(unittest.TestCase):
    def test_parses_eip1559_and_legacy_gas_prices_in_wei(self):
        self.assertEqual(
            _gas_price_wei({"high": {"maxFeePerGas": "22000000000"}}),
            Decimal("22000000000"),
        )
        self.assertEqual(_gas_price_wei({"fast": "1200000000"}), Decimal("1200000000"))

    def test_native_usd_price_derived_from_native_wei_usdc_ratio(self):
        price = _usd_price_from_spot_response({
            NATIVE_TOKEN_SENTINEL: "3000000000000000000000",
            USDC: "1000000000000000000",
        }, NATIVE_TOKEN_SENTINEL, USDC)
        self.assertEqual(price, Decimal("3000"))

    def test_rejects_non_native_wei_spot_scale(self):
        with self.assertRaisesRegex(NetworkFeeProviderError, "sentinel"):
            _usd_price_from_spot_response({
                NATIVE_TOKEN_SENTINEL: "3000.25",
                USDC: "1.001",
            }, NATIVE_TOKEN_SENTINEL, USDC)

    def test_rejects_missing_or_bad_usdc_anchor(self):
        with self.assertRaisesRegex(NetworkFeeProviderError, "omitted"):
            _usd_price_from_spot_response({}, NATIVE_TOKEN_SENTINEL, USDC)
        with self.assertRaisesRegex(NetworkFeeProviderError, "scale"):
            _usd_price_from_spot_response({
                NATIVE_TOKEN_SENTINEL: "1000000000000000000",
                USDC: "900000000000000000",
            }, NATIVE_TOKEN_SENTINEL, USDC)

    def test_fetches_gas_and_usd_spot_inputs_then_caches_for_20_seconds(self):
        now = [1000]
        opener = FakeOpener()
        provider = OneInchNetworkFeeProvider(
            "test-key", opener=opener, clock=lambda: now[0],
            sleeper=lambda _: None, min_request_interval=0,
        )
        first = provider.get_inputs("ethereum", USDC)
        second = provider.get_inputs("ethereum", USDC)
        self.assertEqual(first, second)
        self.assertEqual(first.chain_id, 1)
        self.assertEqual(first.gas_price_wei, Decimal("20000000000"))
        self.assertEqual(first.native_token_usd, Decimal(1) / (Decimal("333333333333333") / Decimal("1000000000000000000")) )
        self.assertEqual(len(opener.calls), 2)
        spot_request = opener.calls[1]
        self.assertEqual(json.loads(spot_request.data.decode()), {
            "tokens": [NATIVE_TOKEN_SENTINEL, USDC],
        })

    def test_refreshes_after_cache_expiry(self):
        now = [1000]
        opener = FakeOpener()
        provider = OneInchNetworkFeeProvider(
            "test-key", opener=opener, clock=lambda: now[0],
            sleeper=lambda _: None, min_request_interval=0,
        )
        provider.get_inputs("ethereum", USDC)
        now[0] += 21
        provider.get_inputs("ethereum", USDC)
        self.assertEqual(len(opener.calls), 4)

    def test_rejects_missing_usdc_address(self):
        provider = OneInchNetworkFeeProvider("test-key", opener=FakeOpener())
        with self.assertRaisesRegex(NetworkFeeProviderError, "USDC"):
            provider.get_inputs("ethereum", "")


if __name__ == "__main__":
    unittest.main()

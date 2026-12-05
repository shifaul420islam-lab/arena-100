import json
import unittest
from types import SimpleNamespace
from urllib.parse import urlparse, parse_qs

from arena100.oneinch_quotes import (
    OneInchQuoteError, OneInchQuoteProvider, oneinch_chain_id, quote_pair,
)


BASE = "0x1111111111111111111111111111111111111111"
USDC = "0x2222222222222222222222222222222222222222"


class FakeResponse:
    status = 200
    def __init__(self, payload):
        self.payload = payload
    def __enter__(self): return self
    def __exit__(self, *args): return False
    def read(self): return json.dumps(self.payload).encode()


def ask_payload():
    return {
        "srcToken": {"address": USDC, "decimals": 6},
        "dstToken": {"address": BASE, "decimals": 18},
        "dstAmount": "100000000000000000000",
    }


def bid_payload():
    return {
        "srcToken": {"address": BASE, "decimals": 18},
        "dstToken": {"address": USDC, "decimals": 6},
        "dstAmount": "99900000",
    }


class OneInchQuoteTests(unittest.TestCase):
    def provider(self, payloads, captured):
        def opener(request, timeout):
            captured.append(request)
            return FakeResponse(payloads.pop(0))
        return OneInchQuoteProvider(
            api_key="test-key", opener=opener, clock=lambda: 1_700_000_000,
            sleeper=lambda _: None, min_request_interval=0,
        )

    def test_builds_two_sided_quote_for_same_base_quantity(self):
        captured = []
        provider = self.provider([ask_payload(), bid_payload()], captured)
        quote = provider.fetch_executable_quote(
            "ethereum:pool-1", "ethereum", BASE, USDC, "TOKEN", "USDC", 100.0,
        )
        self.assertAlmostEqual(quote.ask_price, 1.0)
        self.assertAlmostEqual(quote.bid_price, 0.999)
        self.assertAlmostEqual(quote.spread_pct, (1.0 - 0.999) / 0.9995 * 100)
        self.assertEqual(provider.request_count, 2)
        self.assertEqual(len(captured), 2)
        self.assertTrue(all(r.headers.get("Authorization") == "Bearer test-key" for r in captured))
        ask_params = parse_qs(urlparse(captured[0].full_url).query)
        bid_params = parse_qs(urlparse(captured[1].full_url).query)
        self.assertEqual(ask_params["amount"], ["100000000"])
        self.assertEqual(bid_params["amount"], ["100000000000000000000"])

    def test_route_options_are_applied_identically_to_both_quote_legs(self):
        captured = []
        provider = self.provider([ask_payload(), bid_payload()], captured)
        provider.fetch_executable_quote(
            "ethereum:pool-1", "ethereum", BASE, USDC, "TOKEN", "USDC", 100.0,
            route_options={"complexityLevel": 2, "parts": 32, "mainRouteParts": 10},
        )
        self.assertEqual(len(captured), 2)
        for request in captured:
            params = parse_qs(urlparse(request.full_url).query)
            self.assertEqual(params["complexityLevel"], ["2"])
            self.assertEqual(params["parts"], ["32"])
            self.assertEqual(params["mainRouteParts"], ["10"])

    def test_quote_timestamp_is_after_slow_two_sided_provider_responses(self):
        clock_state = {"now": 1_700_000_000}
        payloads = [ask_payload(), bid_payload()]

        def opener(request, timeout):
            payload = payloads.pop(0)
            clock_state["now"] += 20
            return FakeResponse(payload)

        provider = OneInchQuoteProvider(
            api_key="test-key", opener=opener,
            clock=lambda: clock_state["now"],
            sleeper=lambda _: None, min_request_interval=0,
        )
        quote = provider.fetch_executable_quote(
            "ethereum:pool-1", "ethereum", BASE, USDC, "TOKEN", "USDC", 100.0,
        )
        self.assertEqual(quote.observed_at_seconds, clock_state["now"])
        self.assertEqual(quote.observed_at_seconds, 1_700_000_040)
        self.assertEqual(quote.require_fresh(clock_state["now"]), quote.spread_pct)

    def test_only_usdc_quote_pairs_are_supported(self):
        provider = OneInchQuoteProvider(api_key="test-key", opener=lambda *a, **k: None)
        with self.assertRaises(ValueError):
            provider.fetch_executable_quote(
                "ethereum:pool-1", "ethereum", BASE, USDC, "TOKEN", "USDT", 100.0,
            )

    def test_unknown_chain_is_rejected(self):
        with self.assertRaises(ValueError):
            oneinch_chain_id("solana")

    def test_known_evm_chain_mappings(self):
        self.assertEqual(oneinch_chain_id("ethereum"), 1)
        self.assertEqual(oneinch_chain_id("base"), 8453)
        self.assertEqual(oneinch_chain_id("polygon"), 137)
        self.assertEqual(oneinch_chain_id("arbitrum"), 42161)

    def test_unexpected_token_address_is_rejected(self):
        payload = ask_payload()
        payload["dstToken"]["address"] = "0x3333333333333333333333333333333333333333"
        captured = []
        provider = self.provider([payload, bid_payload()], captured)
        with self.assertRaises(OneInchQuoteError):
            provider.fetch_executable_quote(
                "ethereum:pool-1", "ethereum", BASE, USDC, "TOKEN", "USDC", 100.0,
            )

    def test_missing_api_key_is_rejected(self):
        with self.assertRaises(ValueError):
            OneInchQuoteProvider(api_key="", opener=lambda *a, **k: None)

    def test_api_key_trims_surrounding_newline(self):
        provider = OneInchQuoteProvider(api_key="  test-key\n", opener=lambda *a, **k: None)
        self.assertEqual(provider.api_key, "test-key")

    def test_api_key_rejects_embedded_control_characters(self):
        with self.assertRaisesRegex(ValueError, "invalid control character"):
            OneInchQuoteProvider(api_key="test\n-key", opener=lambda *a, **k: None)

    def test_dex_pair_is_converted_to_aggregate_route_quote_not_pool_quote(self):
        captured = []
        provider = self.provider([ask_payload(), bid_payload()], captured)
        pair = SimpleNamespace(
            chain_id="ethereum", pair_address="pool-1",
            base_address=BASE, quote_address=USDC,
            base_symbol="TOKEN", quote_symbol="USDC",
        )
        quote = quote_pair(provider, pair, 100.0, 1_700_000_010)
        self.assertEqual(quote.market_id, f"1inch-route:ethereum:{BASE.lower()}:{USDC.lower()}")
        self.assertAlmostEqual(quote.spread_pct, (1.0 - 0.999) / 0.9995 * 100)


if __name__ == "__main__":
    unittest.main()

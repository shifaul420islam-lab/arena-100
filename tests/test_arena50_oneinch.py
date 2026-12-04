import json
import unittest
from urllib.parse import parse_qs, urlparse

from arena50.oneinch import Arena50OneInchQuoteProvider


BASE = "0x1111111111111111111111111111111111111111"
USDT = "0x2222222222222222222222222222222222222222"


class FakeResponse:
    status = 200

    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return json.dumps(self.payload).encode("utf-8")


class FakeOpener:
    def __init__(self):
        self.urls = []

    def __call__(self, request, timeout=15):
        url = request.full_url
        self.urls.append(url)
        if "/token/v1.7/" in url:
            return FakeResponse({
                "chainId": 56,
                "symbol": "USDT",
                "address": USDT,
                "decimals": 18,
                "tags": ["PEG:USD"],
                "isFoT": False,
                "blacklisted": False,
                "tradingRestricted": False,
            })
        params = parse_qs(urlparse(url).query)
        if params["src"][0].lower() == USDT.lower():
            return FakeResponse({
                "srcToken": {"address": USDT, "decimals": 18},
                "dstToken": {"address": BASE, "decimals": 18},
                "dstAmount": "200000000000000000",
                "protocols": [[{"name": "Uniswap V3", "part": 100}]],
                "gas": "180000",
                "estimatedGas": "190000",
            })
        return FakeResponse({
            "srcToken": {"address": BASE, "decimals": 18},
            "dstToken": {"address": USDT, "decimals": 18},
            "dstAmount": "39800000000000000000",
            "protocols": [[{"name": "PancakeSwap", "part": 100}]],
            "gas": "175000",
            "estimatedGas": "185000",
        })


class Arena50StableQuoteTests(unittest.TestCase):
    def test_resolves_trusted_usdc_token_on_chain_and_caches_it(self):
        urls = []

        def opener(request, timeout=15):
            urls.append(request.full_url)
            return FakeResponse([
                {
                    "symbol": "USDC", "address": USDT, "decimals": 18,
                    "tags": ["PEG:USD"], "rating": 100,
                    "blacklisted": False, "tradingRestricted": False,
                    "isFoT": False,
                },
                {
                    "symbol": "USDC", "address": BASE, "decimals": 18,
                    "tags": [], "rating": 999,
                },
            ])

        provider = Arena50OneInchQuoteProvider(
            api_key="test-key", opener=opener, clock=lambda: 2_000_000_000,
            sleeper=lambda _: None,
        )
        first = provider.get_usdc_token("bsc")
        second = provider.get_usdc_token("bsc")
        self.assertEqual(first, second)
        self.assertEqual(first["address"], USDT)
        self.assertEqual(len(urls), 1)
        self.assertIn("/token/v1.7/56/search?", urls[0])

    def test_usdt_route_uses_verified_token_decimals_not_usdc_assumption(self):
        opener = FakeOpener()
        provider = Arena50OneInchQuoteProvider(
            api_key="test-key", opener=opener, clock=lambda: 2_000_000_000,
            sleeper=lambda _: None,
        )
        quote = provider.fetch_executable_quote(
            "1inch-route:56:base:usdt", "bsc", BASE, USDT,
            "NaiWa", "USDT", 40.0,
            route_options={"complexityLevel": 2},
        )
        self.assertEqual(quote.quote_symbol, "USDT")
        self.assertAlmostEqual(quote.ask_price, 200.0)
        self.assertAlmostEqual(quote.bid_price, 199.0)
        self.assertEqual(
            quote.route_diagnostics["ask"]["protocols"],
            [{"name": "Uniswap V3", "part": 100}],
        )
        self.assertEqual(quote.route_diagnostics["bid"]["protocols"],
                         [{"name": "PancakeSwap", "part": 100}])
        self.assertEqual(quote.route_diagnostics["ask"]["estimated_gas"], "190000")
        swap_urls = [url for url in opener.urls if "/swap/v6.1/" in url]
        self.assertEqual(len(swap_urls), 2)
        first_params = parse_qs(urlparse(swap_urls[0]).query)
        self.assertEqual(first_params["amount"][0], "40000000000000000000")
        self.assertEqual(first_params["includeProtocols"], ["true"])
        self.assertEqual(first_params["includeGas"], ["true"])
        self.assertEqual(first_params["complexityLevel"], ["2"])
        second_params = parse_qs(urlparse(swap_urls[1]).query)
        self.assertEqual(second_params["complexityLevel"], ["2"])

    def test_rejects_unsupported_route_diagnostic_options(self):
        provider = Arena50OneInchQuoteProvider(
            api_key="test-key", opener=FakeOpener(),
            clock=lambda: 2_000_000_000, sleeper=lambda _: None,
        )
        with self.assertRaisesRegex(ValueError, "Unsupported"):
            provider.fetch_executable_quote(
                "route", "bsc", BASE, USDT, "NaiWa", "USDT", 40.0,
                route_options={"excludedProtocols": "PANCAKESWAP"},
            )

    def test_rejects_unverified_usd_peg_metadata(self):
        opener = FakeOpener()
        original = opener.__call__

        def unpegged(request, timeout=15):
            response = original(request, timeout)
            if "/token/v1.7/" in request.full_url:
                return FakeResponse({
                    "chainId": 56, "symbol": "USDT", "address": USDT,
                    "decimals": 18, "tags": [],
                })
            return response

        provider = Arena50OneInchQuoteProvider(
            api_key="test-key", opener=unpegged, clock=lambda: 2_000_000_000,
            sleeper=lambda _: None,
        )
        with self.assertRaisesRegex(Exception, "does not verify"):
            provider.fetch_executable_quote(
                "route", "bsc", BASE, USDT, "NaiWa", "USDT", 40.0,
            )


if __name__ == "__main__":
    unittest.main()

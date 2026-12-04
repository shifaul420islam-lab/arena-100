import unittest
from datetime import datetime, timezone
from unittest.mock import Mock
from arena100.market_data import MarketDiscovery, PairFilters, pair_rejection, normalize_pair

NOW = 1_800_000_000_000

def sample_pair():
    return {
        "chainId": "example-chain", "dexId": "example-dex",
        "pairAddress": "pool-1", "url": "https://dexscreener.com/example/pool-1",
        "baseToken": {"symbol": "ABC", "address": "token-a"},
        "quoteToken": {"symbol": "USDC", "address": "token-usdc"},
        "priceUsd": "1.25", "liquidity": {"usd": 50000},
        "volume": {"h24": 25000}, "txns": {"h1": {"buys": 8, "sells": 5}},
        "priceChange": {"h1": 1.2}, "pairCreatedAt": NOW - 86_400_000,
    }

class MarketDataTests(unittest.TestCase):
    def test_discovery_queries_are_broad_seeds_not_a_market_whitelist(self):
        from arena100.market_data import DISCOVERY_QUERIES
        required = {"USDC", "USDT", "WETH", "BTC", "XRP", "DOGE", "LINK", "AVAX", "SUI", "AAVE", "NEAR", "ARB"}
        self.assertTrue(required.issubset(set(DISCOVERY_QUERIES)))
        self.assertGreaterEqual(len(DISCOVERY_QUERIES), 30)

    def test_accepts_liquid_stable_quote_pair(self):
        self.assertIsNone(pair_rejection(sample_pair(), PairFilters(), NOW))

    def test_rejects_non_stable_quote(self):
        pair = sample_pair()
        pair["quoteToken"]["symbol"] = "WETH"
        self.assertEqual(pair_rejection(pair, PairFilters(), NOW), "non_stable_quote")

    def test_rejects_missing_price_and_liquidity(self):
        pair = sample_pair()
        pair["priceUsd"] = None
        self.assertEqual(pair_rejection(pair, PairFilters(), NOW), "invalid_price")
        pair = sample_pair()
        pair["liquidity"] = None
        self.assertEqual(pair_rejection(pair, PairFilters(), NOW), "low_or_missing_liquidity")

    def test_rejects_low_volume_and_no_h1_trades(self):
        pair = sample_pair()
        pair["volume"]["h24"] = 100
        self.assertEqual(pair_rejection(pair, PairFilters(), NOW), "low_or_missing_volume")
        pair = sample_pair()
        pair["txns"]["h1"] = {"buys": 0, "sells": 0}
        self.assertEqual(pair_rejection(pair, PairFilters(), NOW), "insufficient_h1_transactions")

    def test_rejects_new_or_unknown_pool(self):
        pair = sample_pair()
        pair["pairCreatedAt"] = NOW - 1000
        self.assertEqual(pair_rejection(pair, PairFilters(), NOW), "pair_too_new_or_unknown_age")
        pair = sample_pair()
        pair.pop("pairCreatedAt")
        self.assertEqual(pair_rejection(pair, PairFilters(), NOW), "pair_too_new_or_unknown_age")

    def test_rejects_malformed_pair_and_nested_market_fields(self):
        self.assertEqual(pair_rejection(None, PairFilters(), NOW), "invalid_pair")
        cases = [
            ("baseToken", []),
            ("quoteToken", None),
            ("liquidity", "not-an-object"),
            ("volume", []),
            ("txns", "not-an-object"),
        ]
        for field, value in cases:
            pair = sample_pair()
            pair[field] = value
            self.assertIsNotNone(pair_rejection(pair, PairFilters(), NOW), field)

    def test_rejects_missing_price_volume_and_transaction_data(self):
        pair = sample_pair()
        pair.pop("priceUsd")
        self.assertEqual(pair_rejection(pair, PairFilters(), NOW), "invalid_price")
        pair = sample_pair()
        pair["volume"] = {}
        self.assertEqual(pair_rejection(pair, PairFilters(), NOW), "low_or_missing_volume")
        pair = sample_pair()
        pair.pop("txns")
        self.assertEqual(pair_rejection(pair, PairFilters(), NOW), "insufficient_h1_transactions")

    def test_rejects_missing_token_addresses(self):
        for token_field in ("baseToken", "quoteToken"):
            pair = sample_pair()
            pair[token_field]["address"] = ""
            self.assertEqual(pair_rejection(pair, PairFilters(), NOW), "missing_identity")

    def test_rejects_blank_chain_or_pool_address(self):
        for field in ("chainId", "pairAddress"):
            pair = sample_pair()
            pair[field] = "  "
            self.assertEqual(pair_rejection(pair, PairFilters(), NOW), "missing_identity")

    def test_normalizes_observation_without_indicators(self):
        item = normalize_pair(sample_pair(), "2026-11-30T00:00:00+00:00", "search:USDC")
        self.assertEqual(item.chain_id, "example-chain")
        self.assertEqual(item.price_usd, 1.25)
        self.assertEqual(item.h1_buys, 8)
        self.assertEqual(item.source, "search:USDC")
        self.assertFalse(hasattr(item, "rsi"))

class MarketDiscoveryIdentityTests(unittest.TestCase):
    def _pair(self, chain, address):
        pair = sample_pair()
        pair["chainId"] = chain
        pair["pairAddress"] = address
        pair["pairCreatedAt"] = int(datetime.now(timezone.utc).timestamp() * 1000) - 86_400_000
        return pair

    def _client(self, query_results):
        client = Mock()
        client.request_count = 0
        client.latest_profiles.return_value = []
        client.latest_boosts.return_value = []
        client.search_pairs.side_effect = lambda query: query_results[query]
        return client

    def test_malformed_provider_rows_are_rejected_without_crashing_cycle(self):
        good = self._pair("ethereum", "pool-good")
        malformed = self._pair("ethereum", "pool-bad")
        malformed["liquidity"] = "broken"
        client = self._client({"USDC": [None, {"chainId": "ethereum"}, malformed, good]})
        result = MarketDiscovery(client=client, queries=("USDC",),
                                 max_token_expansions=0).collect()
        self.assertEqual(result.raw_pair_count, 2)
        self.assertEqual(result.eligible_pair_count, 1)
        self.assertEqual(len(result.observations), 1)
        self.assertEqual(result.rejected.get("low_or_missing_liquidity"), 1)

    def test_duplicate_pool_from_multiple_queries_is_counted_once(self):
        pair = self._pair("ethereum", "pool-same")
        client = self._client({"USDC": [pair], "USDT": [dict(pair)]})
        result = MarketDiscovery(client=client, queries=("USDC", "USDT"),
                                 max_token_expansions=0).collect()
        self.assertEqual(result.raw_pair_count, 1)
        self.assertEqual(result.eligible_pair_count, 1)
        self.assertEqual(len(result.observations), 1)
        self.assertEqual(result.observations[0].pair_address, "pool-same")

    def test_same_tickers_on_different_chains_remain_separate_pools(self):
        first = self._pair("ethereum", "pool-eth")
        second = self._pair("base", "pool-base")
        client = self._client({"USDC": [first, second]})
        result = MarketDiscovery(client=client, queries=("USDC",),
                                 max_token_expansions=0).collect()
        identities = {(item.chain_id, item.pair_address) for item in result.observations}
        self.assertEqual(result.raw_pair_count, 2)
        self.assertEqual(result.eligible_pair_count, 2)
        self.assertEqual(identities, {("ethereum", "pool-eth"), ("base", "pool-base")})


class DexScreenerRetryTests(unittest.TestCase):
    class _Response:
        status = 200
        def __enter__(self):
            return self
        def __exit__(self, *args):
            return False
        def read(self):
            return b'{"pairs": []}'

    def test_retries_transient_timeout_then_returns_payload(self):
        from arena100.market_data import DexScreenerClient
        calls = []
        def opener(request, timeout):
            calls.append((request.full_url, timeout))
            if len(calls) == 1:
                raise TimeoutError("temporary read timeout")
            return self._Response()
        sleeps = []
        client = DexScreenerClient(opener=opener, sleeper=sleeps.append)
        result = client.search_pairs("USDC")
        self.assertEqual(result, [])
        self.assertEqual(len(calls), 2)
        self.assertEqual(client.request_count, 2)
        self.assertIn(0.75, sleeps)

    def test_fails_closed_after_bounded_transient_retries(self):
        from arena100.market_data import DexScreenerClient, DexScreenerError
        calls = []
        def opener(request, timeout):
            calls.append(request.full_url)
            raise TimeoutError("provider remains unavailable")
        client = DexScreenerClient(opener=opener, sleeper=lambda _: None)
        with self.assertRaisesRegex(DexScreenerError, "after 3 attempts"):
            client.search_pairs("USDC")
        self.assertEqual(len(calls), 3)
        self.assertEqual(client.request_count, 3)


if __name__ == "__main__":
    unittest.main()

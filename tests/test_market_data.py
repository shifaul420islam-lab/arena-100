import unittest
from arena100.market_data import PairFilters, pair_rejection, normalize_pair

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

    def test_normalizes_observation_without_indicators(self):
        item = normalize_pair(sample_pair(), "2026-11-30T00:00:00+00:00", "search:USDC")
        self.assertEqual(item.chain_id, "example-chain")
        self.assertEqual(item.price_usd, 1.25)
        self.assertEqual(item.h1_buys, 8)
        self.assertEqual(item.source, "search:USDC")
        self.assertFalse(hasattr(item, "rsi"))

if __name__ == "__main__":
    unittest.main()

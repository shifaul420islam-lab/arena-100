import unittest
from types import SimpleNamespace
from unittest.mock import patch

from arena50.market import Arena50Market, TrackedPair, MarketObservationError

class FakeClient:
    def __init__(self, payloads):
        self.payloads = list(payloads)
        self.calls = []
    def _get(self, path, params=None, tier="dex"):
        self.calls.append(path)
        if not self.payloads:
            raise AssertionError("Unexpected API call")
        return self.payloads.pop(0)

class Arena50MarketTests(unittest.TestCase):
    def test_discovery_uses_rolling_token_feeds_not_a_coin_symbol_allowlist(self):
        result = SimpleNamespace(
            observations=[], raw_pair_count=12, eligible_pair_count=0,
            chain_ids=["ethereum"],
        )
        with patch("arena50.market.MarketDiscovery") as discovery:
            discovery.return_value.collect.return_value = result
            market = Arena50Market(client=FakeClient([]))
            market.discover()
        kwargs = discovery.call_args.kwargs
        self.assertEqual(kwargs["queries"], ())
        self.assertEqual(kwargs["max_token_expansions"], 250)
        self.assertEqual(market.discovery_diagnostics["symbol_search_queries"], [])
        self.assertEqual(
            market.discovery_diagnostics["source"],
            "DexScreener latest token profile and boost feeds",
        )

    def test_refreshes_only_tracked_pairs_and_exposes_freshness(self):
        now = 1_800_000_000.0
        row = {
            "chainId":"ethereum","dexId":"uniswap","pairAddress":"0xpair",
            "url":"https://dexscreener.com/ethereum/0xpair",
            "baseToken":{"address":"0xtoken","symbol":"TOK"},
            "quoteToken":{"address":"0xusd","symbol":"USDC"},
            "priceUsd":"1.25","liquidity":{"usd":50000},
            "volume":{"h24":120000},"txns":{"h1":{"buys":10,"sells":5}},
            "priceChange":{"h1":2.5},"pairCreatedAt":now*1000-86400000
        }
        client=FakeClient([{"pairs":[row]}])
        market=Arena50Market(client=client,clock=lambda:now)
        market.set_tracked_pairs([TrackedPair("ethereum","0xpair")])
        result=market.refresh()
        self.assertEqual(len(result),1)
        self.assertEqual(result[0].price_usd,1.25)
        self.assertTrue(market.health()["healthy"])
        self.assertFalse(market.health()["execution_enabled"])
        self.assertEqual(client.calls,["/latest/dex/pairs/ethereum/0xpair"])

    def test_retries_only_missing_tracked_pair_after_batch_refresh(self):
        now = 1_800_000_000.0
        def make_row(address, symbol):
            return {
                "chainId": "ethereum", "dexId": "uniswap",
                "pairAddress": address,
                "url": f"https://dexscreener.com/ethereum/{address}",
                "baseToken": {"address": f"0x{symbol.lower()}", "symbol": symbol},
                "quoteToken": {"address": "0xusd", "symbol": "USDC"},
                "priceUsd": "1.25", "liquidity": {"usd": 50000},
                "volume": {"h24": 120000},
                "txns": {"h1": {"buys": 10, "sells": 5}},
                "priceChange": {"h1": 2.5},
                "pairCreatedAt": now * 1000 - 86400000,
            }
        first = make_row("0xpair-a", "TOKA")
        second = make_row("0xpair-b", "TOKB")
        client = FakeClient([{"pairs": [first]}, {"pairs": [second]}])
        market = Arena50Market(client=client, clock=lambda: now)
        market.set_tracked_pairs([
            TrackedPair("ethereum", "0xpair-a"),
            TrackedPair("ethereum", "0xpair-b"),
        ])

        observations = market.refresh()

        self.assertEqual(
            {item.pair_address for item in observations},
            {"0xpair-a", "0xpair-b"},
        )
        self.assertEqual(
            client.calls,
            [
                "/latest/dex/pairs/ethereum/0xpair-a,0xpair-b",
                "/latest/dex/pairs/ethereum/0xpair-b",
            ],
        )
        self.assertTrue(market.health()["healthy"])
        self.assertEqual(market.health()["fresh_pairs"], 2)

    def test_no_tracked_pairs_fails_closed(self):
        market=Arena50Market(client=FakeClient([]))
        with self.assertRaises(MarketObservationError):
            market.refresh()

    def test_observation_interval_cannot_be_faster_than_20_seconds(self):
        with self.assertRaises(ValueError):
            Arena50Market(interval_seconds=19)

if __name__ == "__main__":
    unittest.main()

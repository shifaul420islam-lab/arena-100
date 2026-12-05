import unittest
import json
import tempfile
from pathlib import Path
from datetime import datetime
from types import SimpleNamespace

from arena100.quote_validation import ExecutableQuote
from arena100.market_data import DISCOVERY_QUERIES
from arena100.oneinch_quotes import OneInchQuoteError
from arena100.strategies import MarketSnapshot
from arena50.catalog import BOT_CATALOG
from arena50.live_round import Arena50LiveRoundDriver

NOW = 2_000_000_000
BASE = "0x1111111111111111111111111111111111111111"
USDC = "0x2222222222222222222222222222222222222222"
ROUTE = f"1inch-route:ethereum:{BASE}:{USDC}"


def make_pair(address, liquidity, volume):
    return SimpleNamespace(
        chain_id="ethereum", pair_address=address,
        base_address="0x" + format(sum(address.encode("utf-8")) % (1 << 160), "040x"),
        quote_address=USDC,
        base_symbol="TOKEN", quote_symbol="USDC",
        liquidity_usd=liquidity, volume_24h_usd=volume,
    )


def make_bundle(pair):
    quote = ExecutableQuote(
        market_id=ROUTE, chain_id="ethereum",
        base_address=BASE, quote_address=USDC,
        base_symbol="TOKEN", quote_symbol="USDC",
        bid_price=99.9, ask_price=100.1, notional_usd=40.0,
        observed_at_seconds=NOW, provider="test-aggregate",
    )
    snapshot = MarketSnapshot(
        close=100.0, ema_fast=90.0, ema_slow=100.0, ema_long=110.0,
        rsi=95.0, volume_ratio=.1, adx=5.0, atr_pct=1.0,
        macd_hist=-.5, breakout_pct=0.0, vwap_gap_pct=-1.0,
        momentum_15m=-.5, momentum_1h=-.5, momentum_4h=-.5,
        bb_percent_b=1.0, range_position=.1, trend_strength=5.0,
        spread_pct=quote.spread_pct,
    )
    return SimpleNamespace(
        symbol="TOKEN/USDC", dex_pair_address=pair.pair_address,
        quote_market_id=ROUTE, quote=quote, snapshot=snapshot,
        candle_token="base", candles_15m=[1] * 240,
        candles_1h=[1] * 30, candles_4h=[1] * 30,
    )


class FakeMarket:
    def __init__(self, pairs):
        self.discovered_pairs = pairs
        self.tracked = []
        self.last_observed = {}
        self.discovery_queries = None
        self.discovery_filters = None
        self.discover_calls = 0
    def discover(self, filters=None, queries=()):
        self.discover_calls += 1
        self.discovery_queries = tuple(queries)
        self.discovery_filters = filters
        return []
    def set_tracked_pairs(self, pairs):
        self.tracked = list(pairs)
    def refresh(self):
        rows = []
        for tracked in self.tracked:
            selected = next(p for p in self.discovered_pairs
                            if p.pair_address == tracked.pair_address)
            row = SimpleNamespace(
                chain_id=selected.chain_id, pair_address=selected.pair_address,
                price_usd=100.0, liquidity_usd=selected.liquidity_usd,
                volume_24h_usd=selected.volume_24h_usd,
            )
            self.last_observed[(row.chain_id, row.pair_address)] = row
            rows.append(row)
        return rows
    def health(self, max_age_seconds=45):
        return {"healthy": True, "fresh_pairs": len(self.tracked)}


class FakeLiveData:
    def __init__(self, spread_by_pair=None, mismatched_pairs=(), unavailable_pairs=(), crossed_pairs=(), fetch_spread_by_pair=None, recheck_spread_by_pair=None):
        self.spread_by_pair = spread_by_pair or {}
        self.fetch_spread_by_pair = fetch_spread_by_pair or {}
        self.recheck_spread_by_pair = recheck_spread_by_pair or {}
        self.mismatched_pairs = set(mismatched_pairs)
        self.unavailable_pairs = set(unavailable_pairs)
        self.crossed_pairs = set(crossed_pairs)
        self.fetch_calls = []
        self.quote_calls = []

    def quote(self, pair, now_seconds, quote_notional_usd):
        self.quote_calls.append(pair.pair_address)
        if pair.pair_address in self.unavailable_pairs:
            raise OneInchQuoteError("1inch HTTP 400")
        if pair.pair_address in self.crossed_pairs:
            raise OneInchQuoteError(
                "1inch returned an invalid two-sided market: Ask cannot be below bid"
            )
        calls_for_pair = self.quote_calls.count(pair.pair_address)
        spread = self.spread_by_pair.get(pair.pair_address, 0.20)
        if calls_for_pair >= 2 and pair.pair_address in self.recheck_spread_by_pair:
            spread = self.recheck_spread_by_pair[pair.pair_address]
        mid = 100.0
        half = mid * spread / 200.0
        return ExecutableQuote(
            market_id=ROUTE, chain_id="ethereum",
            base_address=BASE, quote_address=USDC,
            base_symbol="TOKEN", quote_symbol="USDC",
            bid_price=mid-half, ask_price=mid+half,
            notional_usd=quote_notional_usd,
            observed_at_seconds=NOW, provider="test-aggregate",
        )

    def fetch(self, pair, now_seconds, quote_notional_usd):
        self.pair = pair
        self.notional = quote_notional_usd
        self.fetch_calls.append(pair.pair_address)
        if pair.pair_address in self.mismatched_pairs:
            from arena50.live_data import CandleQuoteMismatchError
            raise CandleQuoteMismatchError("test candle/route mismatch")
        bundle = make_bundle(pair)
        bundle.symbol = (
            f"{pair.base_symbol}/{pair.quote_symbol}"
            f"@{pair.chain_id}:{pair.base_address.lower()}"
        )
        bundle.quote = self.quote(pair, now_seconds, quote_notional_usd)
        if pair.pair_address in self.fetch_spread_by_pair:
            fresh_spread = self.fetch_spread_by_pair[pair.pair_address]
            half = 100.0 * fresh_spread / 200.0
            bundle.quote = ExecutableQuote(
                market_id=ROUTE, chain_id="ethereum",
                base_address=BASE, quote_address=USDC,
                base_symbol="TOKEN", quote_symbol="USDC",
                bid_price=100.0-half, ask_price=100.0+half,
                notional_usd=quote_notional_usd,
                observed_at_seconds=NOW, provider="test-aggregate",
            )
        bundle.snapshot = MarketSnapshot(
            close=100.0, ema_fast=90.0, ema_slow=100.0, ema_long=110.0,
            rsi=95.0, volume_ratio=.1, adx=5.0, atr_pct=1.0,
            macd_hist=-.5, breakout_pct=0.0, vwap_gap_pct=-1.0,
            momentum_15m=-.5, momentum_1h=-.5, momentum_4h=-.5,
            bb_percent_b=1.0, range_position=.1, trend_strength=5.0,
            spread_pct=bundle.quote.spread_pct,
        )
        return bundle


class Arena50LiveRoundTests(unittest.TestCase):
    def test_discovery_searches_quote_asset_not_a_base_coin_allowlist(self):
        pair = make_pair("pool-query", 200_000, 500_000)
        market = FakeMarket([])
        def discover(filters=None, queries=()):
            market.discovery_queries = tuple(queries)
            market.discovery_filters = filters
            market.discovered_pairs = [pair]
            return []
        market.discover = discover
        driver = Arena50LiveRoundDriver(
            market, FakeLiveData(), clock=lambda: NOW,
        )
        driver.discover_and_select()
        self.assertEqual(market.discovery_queries, DISCOVERY_QUERIES)
        self.assertFalse(market.discovery_filters.require_stable_quote)

    def test_builds_bounded_multi_coin_universe_instead_of_one_shared_pair(self):
        pairs = [
            make_pair(f"pool-{index}", 500_000-index*1000, 900_000-index*1000)
            for index in range(1, 5)
        ]
        market = FakeMarket(pairs)
        driver = Arena50LiveRoundDriver(
            market, FakeLiveData(), clock=lambda: NOW,
        )
        driver.discover_and_select()
        self.assertEqual(len(driver.selected_pairs), 4)
        self.assertEqual(len(market.tracked), 4)
        self.assertEqual(driver.market_selection_diagnostics["active_market_count"], 4)
        self.assertEqual(
            {pair.pair_address for pair in driver.selected_pairs},
            {pair.pair_address for pair in pairs[:4]},
        )

    def test_supports_eight_independently_evaluated_active_markets(self):
        pairs = [
            make_pair(f"pool-eight-{index}", 900_000-index*10_000, 1_000_000-index*10_000)
            for index in range(1, 9)
        ]
        driver = Arena50LiveRoundDriver(
            FakeMarket(pairs), FakeLiveData(), clock=lambda: NOW,
        )
        driver.discover_and_select()
        self.assertEqual(len(driver.selected_pairs), 8)
        self.assertEqual(driver.market_selection_diagnostics["active_market_count"], 8)
        self.assertEqual(driver.market_selection_diagnostics["active_market_limit"], 8)
        bundles, _ = driver._fetch_common_bundles()
        self.assertEqual(len(bundles), 8)

    def test_deduplicates_same_base_token_across_different_pool_quote_assets(self):
        primary = make_pair("pool-token-usdc", 300_000, 500_000)
        duplicate = make_pair("pool-token-weth", 500_000, 900_000)
        duplicate.base_address = primary.base_address
        duplicate.quote_symbol = "WETH"
        duplicate.quote_address = "0x4444444444444444444444444444444444444444"
        market = FakeMarket([primary, duplicate])
        driver = Arena50LiveRoundDriver(
            market, FakeLiveData(), clock=lambda: NOW,
        )
        driver.discover_and_select()
        self.assertEqual(len(driver.selected_pairs), 1)
        self.assertEqual(driver.selected_pairs[0].pair_address, "pool-token-weth")

    def test_higher_liquidity_non_usdc_pool_can_supply_same_base_token(self):
        usdc = make_pair("pool-token-usdc-lower-liquidity", 200_000, 400_000)
        weth = make_pair("pool-token-weth-higher-liquidity", 900_000, 1_200_000)
        weth.base_address = usdc.base_address
        weth.quote_symbol = "WETH"
        weth.quote_address = "0x4444444444444444444444444444444444444444"
        driver = Arena50LiveRoundDriver(
            FakeMarket([weth, usdc]), FakeLiveData(), clock=lambda: NOW,
        )
        driver.discover_and_select()
        self.assertEqual(
            [pair.pair_address for pair in driver.selected_pairs],
            ["pool-token-weth-higher-liquidity"],
        )
        discovery = driver.market_selection_diagnostics["discovery_diagnostics"]
        self.assertEqual(discovery["discovered_pair_count"], 2)
        self.assertEqual(discovery["quote_symbol_counts"], {"USDC": 1, "WETH": 1})
        self.assertEqual(discovery["non_stable_base_usdc_pairs_before_chain_filter"], 1)
        self.assertEqual(discovery["supported_usdc_candidates"], 1)
        self.assertEqual(discovery["supported_provider_candidates_any_quote"], 2)
        self.assertEqual(discovery["unique_base_token_count_across_chains"], 1)
        self.assertEqual(discovery["unique_chain_base_token_count"], 1)
        self.assertEqual(discovery["duplicate_pools_collapsed"], 1)
        self.assertEqual(discovery["execution_quote_asset"], "USDC")

    def test_live_tick_bundle_fetches_every_active_market_with_unique_identity(self):
        pairs = [make_pair("pool-multi-a", 500_000, 900_000),
                 make_pair("pool-multi-b", 400_000, 800_000)]
        market = FakeMarket(pairs)
        driver = Arena50LiveRoundDriver(
            market, FakeLiveData(), clock=lambda: NOW,
        )
        driver.discover_and_select()
        bundles, observed_at = driver._fetch_common_bundles()
        self.assertEqual(len(bundles), 2)
        self.assertEqual(len({item.symbol for item in bundles}), 2)
        self.assertEqual(len({item.quote_market_id for item in bundles}), 1)
        self.assertEqual(len(market.tracked), 2)
        self.assertTrue(observed_at)

    def test_selects_highest_liquidity_supported_usdc_pair_deterministically(self):
        low = make_pair("pool-low", 50_000, 900_000)
        high = make_pair("pool-high", 200_000, 100_000)
        market = FakeMarket([low, high])
        driver = Arena50LiveRoundDriver(
            market, FakeLiveData(), clock=lambda: NOW,
        )
        selected = driver.discover_and_select()
        self.assertEqual(selected.pair_address, "pool-high")
        self.assertEqual(market.tracked[0].pair_address, "pool-high")

    def test_prefers_lowest_reconciled_executable_spread_over_liquidity_rank(self):
        high_liquidity = make_pair("pool-high-liquidity", 500_000, 900_000)
        tight_spread = make_pair("pool-tight-spread", 100_000, 300_000)
        medium = make_pair("pool-medium", 250_000, 500_000)
        live_data = FakeLiveData({
            "pool-high-liquidity": 0.80,
            "pool-tight-spread": 0.20,
            "pool-medium": 0.45,
        })
        driver = Arena50LiveRoundDriver(
            FakeMarket([high_liquidity, tight_spread, medium]),
            live_data, clock=lambda: NOW,
        )
        selected = driver.discover_and_select()
        self.assertEqual(selected.pair_address, "pool-tight-spread")
        self.assertEqual(driver.market_selection_diagnostics["quoted_candidates"], 3)
        self.assertAlmostEqual(
            driver.market_selection_diagnostics["selected_spread_pct"], 0.20
        )

    def test_fresh_revalidation_can_promote_candidate_before_candle_probe_cap(self):
        stale_tight = make_pair("pool-stale-tight", 900_000, 900_000)
        fresh_tight = make_pair("pool-fresh-tight", 500_000, 700_000)
        live_data = FakeLiveData(
            {"pool-stale-tight": 0.10, "pool-fresh-tight": 0.80},
            recheck_spread_by_pair={
                "pool-stale-tight": 0.80,
                "pool-fresh-tight": 0.20,
            },
        )
        driver = Arena50LiveRoundDriver(
            FakeMarket([stale_tight, fresh_tight]),
            live_data, clock=lambda: NOW,
            max_active_markets=1, max_candle_probe_candidates=1,
        )
        selected = driver.discover_and_select()
        self.assertEqual(selected.pair_address, "pool-fresh-tight")
        self.assertEqual(live_data.fetch_calls, ["pool-fresh-tight"])
        rows = {
            row["pair_address"]: row
            for row in driver.market_selection_diagnostics["fresh_shortlist_revalidation"]
        }
        self.assertAlmostEqual(rows["pool-stale-tight"]["spread_pct"], 0.80)
        self.assertAlmostEqual(rows["pool-fresh-tight"]["spread_pct"], 0.20)

    def test_active_universe_ranking_uses_fresh_post_candle_quote_not_discovery_quote(self):
        discovery_winner = make_pair("pool-discovery-tight", 900_000, 900_000)
        fresh_winner = make_pair("pool-fresh-tight", 500_000, 700_000)
        live_data = FakeLiveData(
            {"pool-discovery-tight": 0.10, "pool-fresh-tight": 0.80},
            fetch_spread_by_pair={
                "pool-discovery-tight": 0.80,
                "pool-fresh-tight": 0.20,
            },
        )
        driver = Arena50LiveRoundDriver(
            FakeMarket([discovery_winner, fresh_winner]),
            live_data, clock=lambda: NOW, max_active_markets=1,
        )
        selected = driver.discover_and_select()
        self.assertEqual(selected.pair_address, "pool-fresh-tight")
        self.assertAlmostEqual(
            driver.market_selection_diagnostics["selected_spread_pct"], 0.20
        )
        fresh_rows = {
            row["pair_address"]: row
            for row in driver.market_selection_diagnostics["fresh_candle_validated_quotes"]
        }
        self.assertAlmostEqual(fresh_rows["pool-discovery-tight"]["fresh_spread_pct"], 0.80)
        self.assertAlmostEqual(fresh_rows["pool-fresh-tight"]["fresh_spread_pct"], 0.20)
        self.assertIn("fresh post-candle executable quote",
                      driver.market_selection_diagnostics["selection_rule"])

    def test_market_selection_reports_spread_eligible_bot_coverage(self):
        tight = make_pair("pool-tight-016", 500_000, 900_000)
        broader = make_pair("pool-wide-028", 300_000, 600_000)
        live_data = FakeLiveData({
            "pool-tight-016": 0.16,
            "pool-wide-028": 0.28,
        })
        driver = Arena50LiveRoundDriver(
            FakeMarket([tight, broader]), live_data, clock=lambda: NOW,
        )
        selected = driver.discover_and_select()
        self.assertEqual(selected.pair_address, "pool-tight-016")
        self.assertEqual(driver.market_selection_diagnostics["selected_spread_eligible_bots"], 40)
        diagnostics = {
            row["pair_address"]: row
            for row in driver.market_selection_diagnostics["candidate_quotes"]
        }
        self.assertEqual(diagnostics["pool-tight-016"]["spread_eligible_bots"], 40)
        self.assertEqual(diagnostics["pool-wide-028"]["spread_eligible_bots"], 10)
        self.assertIn("unchanged spread ceilings", driver.market_selection_diagnostics["selection_rule"])

    def test_probes_beyond_top_three_and_selects_best_executable_spread(self):
        pairs = [
            make_pair("pool-1", 900_000, 900_000),
            make_pair("pool-2", 800_000, 800_000),
            make_pair("pool-3", 700_000, 700_000),
            make_pair("pool-4", 600_000, 600_000),
            make_pair("pool-5", 500_000, 500_000),
        ]
        live_data = FakeLiveData({
            "pool-1": 0.70, "pool-2": 0.60, "pool-3": 0.50,
            "pool-4": 0.10, "pool-5": 0.20,
        })
        driver = Arena50LiveRoundDriver(
            FakeMarket(pairs), live_data, clock=lambda: NOW,
        )
        selected = driver.discover_and_select()
        self.assertEqual(selected.pair_address, "pool-4")
        self.assertEqual(len(live_data.quote_calls), 15)
        self.assertEqual(driver.market_selection_diagnostics["candidates_probed"], 5)
        self.assertEqual(driver.market_selection_diagnostics["candidate_probe_limit"], 96)
        self.assertEqual(driver.market_selection_diagnostics["candle_probe_limit"], 8)
        self.assertEqual(driver.market_selection_diagnostics["candle_candidates_probed"], 5)

    def test_candidate_search_expands_to_96_without_expanding_candle_probe_cap(self):
        pairs = []
        for index in range(1, 98):
            pair = make_pair(
                f"pool-expanded-{index:02d}",
                1_000_000-index, 1_000_000-index,
            )
            pair.base_address = "0x" + format(index, "040x")
            pairs.append(pair)
        live_data = FakeLiveData()
        driver = Arena50LiveRoundDriver(
            FakeMarket(pairs), live_data, clock=lambda: NOW,
            max_candle_probe_candidates=8,
        )
        driver.discover_and_select()
        self.assertEqual(driver.market_selection_diagnostics["candidate_probe_limit"], 96)
        self.assertEqual(driver.market_selection_diagnostics["candidates_probed"], 96)
        self.assertEqual(driver.market_selection_diagnostics["candle_probe_limit"], 8)
        self.assertEqual(driver.market_selection_diagnostics["candle_candidates_probed"], 8)
        self.assertNotIn("pool-expanded-97", live_data.quote_calls)
        self.assertNotIn("pool-expanded-65", live_data.fetch_calls)

    def test_skips_candidate_with_insufficient_ema200_history(self):
        shallow = make_pair("pool-shallow-history", 500_000, 900_000)
        valid = make_pair("pool-full-history", 300_000, 500_000)
        live_data = FakeLiveData()
        original_fetch = live_data.fetch

        def fetch_with_shallow_history(pair, now_seconds, quote_notional_usd):
            if pair.pair_address == "pool-shallow-history":
                raise ValueError(
                    "15m strategy snapshot requires 201 completed candles for EMA200; received 197"
                )
            return original_fetch(pair, now_seconds, quote_notional_usd)

        live_data.fetch = fetch_with_shallow_history
        driver = Arena50LiveRoundDriver(
            FakeMarket([shallow, valid]), live_data, clock=lambda: NOW,
        )
        selected = driver.discover_and_select()
        self.assertEqual(selected.pair_address, "pool-full-history")
        rejected = driver.market_selection_diagnostics["rejected_candidates"]
        self.assertIn("received 197", rejected[0]["reason"])

    def test_skips_unverified_stable_quote_metadata_and_tries_next_market(self):
        unverified = make_pair("pool-unverified-stable", 500_000, 900_000)
        valid = make_pair("pool-valid-stable", 300_000, 500_000)
        live_data = FakeLiveData()
        original_quote = live_data.quote

        def quote_with_unverified_stable(pair, now_seconds, quote_notional_usd):
            if pair.pair_address == "pool-unverified-stable":
                raise OneInchQuoteError("1inch does not verify this token as USD-pegged")
            return original_quote(pair, now_seconds, quote_notional_usd)

        live_data.quote = quote_with_unverified_stable
        driver = Arena50LiveRoundDriver(
            FakeMarket([unverified, valid]), live_data, clock=lambda: NOW,
        )
        selected = driver.discover_and_select()
        self.assertEqual(selected.pair_address, "pool-valid-stable")
        self.assertIn("does not verify this token as USD-pegged",
                      driver.market_selection_diagnostics["rejected_candidates"][0]["reason"])

    def test_skips_candidate_with_non_six_decimal_usdc_metadata(self):
        incompatible = make_pair("pool-incompatible-usdc", 500_000, 900_000)
        valid = make_pair("pool-valid-usdc", 300_000, 500_000)
        live_data = FakeLiveData({"pool-valid-usdc": 0.20})
        original_quote = live_data.quote

        def quote_with_metadata_rejection(pair, now_seconds, quote_notional_usd):
            if pair.pair_address == "pool-incompatible-usdc":
                raise OneInchQuoteError("USDC source decimals must be six")
            return original_quote(pair, now_seconds, quote_notional_usd)

        live_data.quote = quote_with_metadata_rejection
        driver = Arena50LiveRoundDriver(
            FakeMarket([incompatible, valid]), live_data, clock=lambda: NOW,
        )
        selected = driver.discover_and_select()
        self.assertEqual(selected.pair_address, "pool-valid-usdc")
        self.assertIn(
            "USDC source decimals must be six",
            driver.market_selection_diagnostics["rejected_candidates"][0]["reason"],
        )

    def test_skips_price_mismatched_pool_and_selects_next_reconciled_candidate(self):
        bad = make_pair("pool-mismatch", 500_000, 900_000)
        good = make_pair("pool-good", 300_000, 500_000)
        live_data = FakeLiveData(
            {"pool-good": 0.35}, mismatched_pairs={"pool-mismatch"}
        )
        driver = Arena50LiveRoundDriver(
            FakeMarket([bad, good]), live_data, clock=lambda: NOW,
        )
        selected = driver.discover_and_select()
        self.assertEqual(selected.pair_address, "pool-good")
        self.assertEqual(
            driver.market_selection_diagnostics["rejected_candidates"][0]["pair_address"],
            "pool-mismatch",
        )

    def test_skips_candidate_with_crossed_1inch_quote_and_uses_next_market(self):
        crossed = make_pair("pool-crossed-quote", 500_000, 900_000)
        valid = make_pair("pool-valid-after-crossed", 300_000, 500_000)
        live_data = FakeLiveData(crossed_pairs={"pool-crossed-quote"})
        driver = Arena50LiveRoundDriver(
            FakeMarket([crossed, valid]), live_data, clock=lambda: NOW,
        )
        selected = driver.discover_and_select()
        self.assertEqual(selected.pair_address, "pool-valid-after-crossed")
        rejected = driver.market_selection_diagnostics["rejected_candidates"]
        self.assertEqual(rejected[0]["pair_address"], "pool-crossed-quote")
        self.assertIn("Ask cannot be below bid", rejected[0]["reason"])
        self.assertIn("pool-valid-after-crossed", live_data.fetch_calls)

    def test_skips_crossed_quote_on_fresh_post_candle_requote(self):
        crossed = make_pair("pool-crossed-after-candles", 500_000, 900_000)
        valid = make_pair("pool-valid-after-requote", 300_000, 500_000)
        live_data = FakeLiveData()
        original_fetch = live_data.fetch

        def fetch_with_crossed_requote(pair, now_seconds, quote_notional_usd):
            if pair.pair_address == "pool-crossed-after-candles":
                raise OneInchQuoteError(
                    "1inch returned an invalid two-sided market: Ask cannot be below bid"
                )
            return original_fetch(pair, now_seconds, quote_notional_usd)

        live_data.fetch = fetch_with_crossed_requote
        driver = Arena50LiveRoundDriver(
            FakeMarket([crossed, valid]), live_data, clock=lambda: NOW,
        )
        selected = driver.discover_and_select()
        self.assertEqual(selected.pair_address, "pool-valid-after-requote")
        self.assertIn("Fresh executable route rejected",
                      driver.market_selection_diagnostics["rejected_candidates"][0]["reason"])

    def test_skips_candidate_when_geckoterminal_returns_pool_404(self):
        from arena50.gecko import GeckoTerminalError

        missing = make_pair("pool-gecko-404", 500_000, 900_000)
        valid = make_pair("pool-valid-after-gecko-404", 300_000, 500_000)
        live_data = FakeLiveData()
        original_fetch = live_data.fetch

        def fetch_with_missing_pool(pair, now_seconds, quote_notional_usd):
            if pair.pair_address == "pool-gecko-404":
                raise GeckoTerminalError("GeckoTerminal HTTP 404")
            return original_fetch(pair, now_seconds, quote_notional_usd)

        live_data.fetch = fetch_with_missing_pool
        driver = Arena50LiveRoundDriver(
            FakeMarket([missing, valid]), live_data, clock=lambda: NOW,
        )
        selected = driver.discover_and_select()
        self.assertEqual(selected.pair_address, "pool-valid-after-gecko-404")
        rejected = driver.market_selection_diagnostics["rejected_candidates"]
        self.assertEqual(rejected[0]["pair_address"], "pool-gecko-404")
        self.assertIn("GeckoTerminal pool candles unavailable", rejected[0]["reason"])

    def test_skips_candidate_without_executable_1inch_route(self):
        no_route = make_pair("pool-no-route", 500_000, 900_000)
        valid = make_pair("pool-valid-route", 300_000, 500_000)
        live_data = FakeLiveData(unavailable_pairs={"pool-no-route"})
        driver = Arena50LiveRoundDriver(
            FakeMarket([no_route, valid]), live_data, clock=lambda: NOW,
        )
        selected = driver.discover_and_select()
        self.assertEqual(selected.pair_address, "pool-valid-route")
        self.assertIn("No executable 1inch route", driver.market_selection_diagnostics["rejected_candidates"][0]["reason"])

    def test_refuses_selection_when_all_candidate_candles_disagree(self):
        pairs = [
            make_pair("pool-a", 500_000, 900_000),
            make_pair("pool-b", 300_000, 500_000),
        ]
        driver = Arena50LiveRoundDriver(
            FakeMarket(pairs), FakeLiveData(mismatched_pairs={"pool-a", "pool-b"}),
            clock=lambda: NOW,
        )
        with self.assertRaisesRegex(RuntimeError, "No shortlisted market"):
            driver.discover_and_select()
        self.assertEqual(
            driver.market_selection_diagnostics["status"],
            "NO_RECONCILED_CANDIDATE",
        )

    def test_excludes_stablecoin_base_pairs_from_directional_market_selection(self):
        stable = SimpleNamespace(
            chain_id="cronos", pair_address="stable-pool",
            base_address=BASE, quote_address=USDC,
            base_symbol="USDC", quote_symbol="USDC",
            liquidity_usd=9_000_000, volume_24h_usd=9_000_000,
        )
        volatile = make_pair("volatile-pool", 200_000, 500_000)
        driver = Arena50LiveRoundDriver(
            FakeMarket([stable, volatile]), FakeLiveData(), clock=lambda: NOW,
        )
        selected = driver.discover_and_select()
        self.assertEqual(selected.pair_address, "volatile-pool")

    def test_preflight_does_not_repeat_full_reselection_inside_candle_cache_window(self):
        pairs = [
            make_pair("pool-wide-a", 500_000, 900_000),
            make_pair("pool-wide-b", 400_000, 800_000),
        ]
        market = FakeMarket(pairs)
        live_data = FakeLiveData({
            "pool-wide-a": 0.80,
            "pool-wide-b": 0.90,
        })
        driver = Arena50LiveRoundDriver(
            market, live_data, clock=lambda: NOW,
        )

        first = driver.preflight()
        discovery_calls_after_first = market.discover_calls
        self.assertEqual(
            driver.market_selection_diagnostics["final_quote_reselection_attempts"],
            1,
        )

        second = driver.preflight()

        self.assertEqual(second.bots_evaluated, 50)
        self.assertEqual(market.discover_calls, discovery_calls_after_first)
        self.assertTrue(
            driver.market_selection_diagnostics[
                "final_quote_reselection_skipped_due_to_cooldown"
            ]
        )
        self.assertEqual(
            driver.market_selection_diagnostics["final_quote_reselection_attempts"],
            0,
        )

    def test_preflight_evaluates_all_50_without_creating_paper_trades(self):
        pair = make_pair("pool-1", 200_000, 500_000)
        live_data = FakeLiveData()
        driver = Arena50LiveRoundDriver(
            FakeMarket([pair]), live_data, clock=lambda: NOW,
        )
        report = driver.preflight()
        self.assertEqual(report.bots_evaluated, 50)
        self.assertEqual(len(report.decisions), 50)
        self.assertEqual(len({row.bot_id for row in report.decisions}), 50)
        self.assertTrue(all(row.bot_name and row.family and row.entry_rule for row in report.decisions))
        self.assertTrue(all(row.parameters and row.spread_ceiling_pct > 0 for row in report.decisions))
        self.assertTrue(all(row.action in {"BUY", "HOLD"} for row in report.decisions))
        self.assertTrue(all(row.raw_action_before_spread_filter in {"BUY", "HOLD"} for row in report.decisions))
        self.assertEqual(
            report.spread_eligible_bots,
            len({row.bot_id for row in report.decisions if row.spread_passed}),
        )
        self.assertEqual(
            report.raw_buy_signals_before_spread,
            sum(row.raw_action_before_spread_filter == "BUY" for row in report.decisions),
        )
        self.assertEqual(
            report.spread_blocked_raw_buy_signals,
            sum(row.raw_action_before_spread_filter == "BUY" and not row.spread_passed
                for row in report.decisions),
        )

    def test_preflight_fetches_and_evaluates_every_active_market(self):
        first = make_pair("pool-preflight-first", 500_000, 900_000)
        second = make_pair("pool-preflight-second", 400_000, 800_000)
        # Ensure fixtures represent two distinct base-token identities.
        second.base_address = "0x3333333333333333333333333333333333333333"
        live_data = FakeLiveData({
            "pool-preflight-first": 0.20,
            "pool-preflight-second": 0.25,
        })
        driver = Arena50LiveRoundDriver(
            FakeMarket([first, second]), live_data, clock=lambda: NOW,
        )
        report = driver.preflight()
        self.assertEqual(set(live_data.fetch_calls), {
            "pool-preflight-first", "pool-preflight-second",
        })
        self.assertEqual(report.bots_evaluated, 50)
        self.assertEqual(len(report.decisions), 100)
        self.assertEqual(
            {(row.bot_id, row.selected_market_symbol) for row in report.decisions},
            {
                (bot.bot_id, symbol)
                for bot in BOT_CATALOG
                for symbol in (
                    "TOKEN/USDC@ethereum:" + first.base_address.lower(),
                    "TOKEN/USDC@ethereum:" + second.base_address.lower(),
                )
            },
        )
        self.assertEqual(report.paper_trades_created, 0)
        self.assertEqual(report.exchange_orders_sent, 0)
        self.assertEqual(report.spread_eligible_bots, len({row.bot_id for row in report.decisions if row.spread_passed}))

    def test_preflight_skips_deterministic_crossed_quote_and_keeps_valid_markets(self):
        first = make_pair("pool-crossed-active", 500_000, 900_000)
        second = make_pair("pool-valid-active", 400_000, 800_000)
        second.base_address = "0x3333333333333333333333333333333333333333"
        live_data = FakeLiveData()
        driver = Arena50LiveRoundDriver(
            FakeMarket([first, second]), live_data, clock=lambda: NOW,
        )
        driver.discover_and_select()
        live_data.crossed_pairs.add(first.pair_address)

        report = driver.preflight()

        self.assertEqual(report.bots_evaluated, 50)
        self.assertEqual(len(report.decisions), 50)
        self.assertTrue(all(row.selected_market_symbol.startswith("TOKEN/USDC@ethereum:") for row in report.decisions))
        self.assertTrue(all(row.selected_market_symbol.endswith(second.base_address.lower()) for row in report.decisions))
        self.assertEqual(len(driver.last_bundle_quote_rejections), 1)
        self.assertEqual(
            driver.last_bundle_quote_rejections[0]["pair_address"],
            first.pair_address,
        )
        self.assertEqual(report.paper_trades_created, 0)
        self.assertEqual(report.exchange_orders_sent, 0)

    def test_preflight_explicitly_reports_when_spread_blocks_all_bots(self):
        pair = make_pair("pool-wide-spread", 500_000, 900_000)
        live_data = FakeLiveData({"pool-wide-spread": 2.0})
        driver = Arena50LiveRoundDriver(
            FakeMarket([pair]), live_data, clock=lambda: NOW,
        )
        report = driver.preflight()
        self.assertEqual(report.bots_evaluated, 50)
        self.assertEqual(report.spread_eligible_bots, 0)
        self.assertEqual(driver.market_selection_diagnostics["final_quote_reselection_attempts"], 1)
        self.assertEqual(report.buy_signals, 0)
        self.assertEqual(report.spread_blocked_raw_buy_signals, 0)
        self.assertTrue(all(not row.spread_passed for row in report.decisions))
        # This fixture has no underlying BUY signals; a wide spread must not
        # disguise ordinary strategy HOLDs as spread-blocked trades.
        self.assertTrue(all(
            row.raw_action_before_spread_filter == "HOLD"
            and row.reason == "Entry conditions not met"
            for row in report.decisions
        ))
        self.assertEqual(report.paper_trades_created, 0)
        self.assertEqual(report.exchange_orders_sent, 0)
        self.assertEqual(report.quote_notional_usd, 40.0)
        self.assertEqual(live_data.notional, 40.0)
        self.assertIn("rsi", report.snapshot_diagnostics)
        self.assertIn("ema_long", report.snapshot_diagnostics)
        self.assertIn("spread_pct", report.snapshot_diagnostics)

    def test_paper_tick_is_blocked_until_bracket_is_confirmed(self):
        pair = make_pair("pool-1", 200_000, 500_000)
        driver = Arena50LiveRoundDriver(
            FakeMarket([pair]), FakeLiveData(),
            official_bracket_confirmed=False, paper_enabled=True,
            clock=lambda: NOW,
        )
        with self.assertRaisesRegex(RuntimeError, "R1g seed order is not verified"):
            driver.paper_tick()

    def test_confirmed_bracket_requires_r1g_seed_order(self):
        pair = make_pair("pool-1", 200_000, 500_000)
        with self.assertRaisesRegex(RuntimeError, "R1g seed artifact is not loaded"):
            Arena50LiveRoundDriver(
                FakeMarket([pair]), FakeLiveData(),
                official_bracket_confirmed=True, paper_enabled=True,
                clock=lambda: NOW,
            )

    def test_confirmed_bracket_rejects_incomplete_r1g_seed_order(self):
        pair = make_pair("pool-1", 200_000, 500_000)
        with tempfile.TemporaryDirectory() as tmp:
            seed_file = Path(tmp) / "r1g-seeds.json"
            seed_file.write_text(json.dumps({
                "source_round": "R1g",
                "source_artifact": "TEST FIXTURE ONLY",
                "rankings": [
                    {"rank": rank, "bot_id": spec.bot_id}
                    for rank, spec in enumerate(BOT_CATALOG[:-1], start=1)
                ],
            }), encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "R1g seed artifact is invalid"):
                Arena50LiveRoundDriver(
                    FakeMarket([pair]), FakeLiveData(),
                    official_bracket_confirmed=True,
                    seed_artifact_path=str(seed_file),
                    paper_enabled=True, clock=lambda: NOW,
                )

    def test_paper_tick_requires_explicit_paper_enablement(self):
        pair = make_pair("pool-1", 200_000, 500_000)
        with tempfile.TemporaryDirectory() as tmp:
            seed_file = Path(tmp) / "r1g-seeds.json"
            seed_file.write_text(json.dumps({
                "source_round": "R1g",
                "source_artifact": "TEST FIXTURE ONLY",
                "rankings": [
                    {"rank": rank, "bot_id": spec.bot_id}
                    for rank, spec in enumerate(BOT_CATALOG, start=1)
                ],
            }), encoding="utf-8")
            driver = Arena50LiveRoundDriver(
                FakeMarket([pair]), FakeLiveData(),
                official_bracket_confirmed=True,
                seed_artifact_path=str(seed_file),
                paper_enabled=False,
                clock=lambda: NOW,
            )
        with self.assertRaisesRegex(RuntimeError, "paper_enabled"):
            driver.paper_tick()


if __name__ == "__main__":
    unittest.main()

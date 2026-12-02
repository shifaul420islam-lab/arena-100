"""Read-only ARENA 50 live provider smoke check; never sends orders."""
from __future__ import annotations

import json
import os
import time

from arena100.candles import (
    GeckoTerminalClient, GeckoTerminalError, gecko_network_for_dex_chain,
)
from arena100.market_data import MarketDiscovery, PairFilters
from arena100.oneinch_quotes import oneinch_chain_id
from arena50.live_data import Arena50CachedLiveMarketData, Arena50LiveMarketData
from arena50.live_round import Arena50LiveRoundDriver
from arena50.catalog import BOT_CATALOG
from arena50.market import Arena50Market, STABLE_BASE_SYMBOLS


def main() -> None:
    discovery = MarketDiscovery(
        filters=PairFilters(
            min_liquidity_usd=25_000,
            min_volume_24h_usd=10_000,
            min_h1_transactions=1,
            min_pair_age_minutes=60,
            require_stable_quote=True,
        ),
        queries=(
            "USDC", "WETH USDC", "ETH USDC", "USDC WETH", "USDC ETH",
            "WBTC USDC", "USDC WBTC", "LINK USDC", "USDC LINK",
            "AAVE USDC", "USDC AAVE",
        ),
        max_token_expansions=0,
    ).collect()

    has_1inch_key = bool(os.environ.get("ONEINCH_API_KEY", "").strip())
    candidates = []
    for pair in discovery.observations:
        if pair.quote_symbol.upper() != "USDC":
            continue
        if pair.base_symbol.upper() in STABLE_BASE_SYMBOLS:
            continue
        try:
            gecko_network_for_dex_chain(pair.chain_id)
            if has_1inch_key:
                oneinch_chain_id(pair.chain_id)
        except ValueError:
            continue
        candidates.append(pair)
    candidates.sort(key=lambda item: (
        -item.liquidity_usd, -item.volume_24h_usd,
        item.chain_id, item.pair_address.lower(),
    ))
    if not candidates:
        raise SystemExit(
            "No eligible USDC pair has the required provider network mappings "
            f"(raw={discovery.raw_pair_count}, eligible={discovery.eligible_pair_count})."
        )

    result = {
        "status": "PASS",
        "mode": "read_only_provider_smoke",
        "dexscreener": {
            "status": "PASS",
            "raw_pairs": discovery.raw_pair_count,
            "eligible_pairs": discovery.eligible_pair_count,
        },
        "geckoterminal": {},
        "oneinch": {"status": "NOT_TESTED", "reason": "ONEINCH_API_KEY is not configured"},
        "orders_sent": 0,
        "paper_trades_created": 0,
    }

    if has_1inch_key:
        observer = Arena50Market(interval_seconds=20)
        # Reuse the just-completed discovery set; do not repeat broad discovery.
        observer.discovered_pairs = list(candidates)
        cached_data = Arena50CachedLiveMarketData(Arena50LiveMarketData())
        # Read-only comparison of up to five distinct token routes.
        # It does not change market selection or execute any trade.
        quote_candidates = []
        seen_routes = set()
        quote_now = int(time.time())
        for candidate in candidates:
            route_key = (candidate.chain_id, str(candidate.base_address).lower(),
                         str(candidate.quote_address).lower())
            if route_key in seen_routes:
                continue
            seen_routes.add(route_key)
            try:
                quote, _ = cached_data.service._quote(candidate, quote_now, 40.0)
                quote_candidates.append({
                    "chain": candidate.chain_id,
                    "symbol": f"{candidate.base_symbol}/{candidate.quote_symbol}",
                    "pair_address": candidate.pair_address,
                    "liquidity_usd": candidate.liquidity_usd,
                    "volume_24h_usd": candidate.volume_24h_usd,
                    "route_spread_pct": quote.spread_pct,
                    "route_mid_price": quote.mid_price,
                    "dex_pool_price_usd": candidate.price_usd,
                    "pool_route_price_gap_pct": (
                        abs(float(candidate.price_usd) - quote.mid_price)
                        / quote.mid_price * 100.0
                    ),
                    "quote_status": "PASS",
                })
            except Exception as exc:
                quote_candidates.append({
                    "chain": candidate.chain_id,
                    "symbol": f"{candidate.base_symbol}/{candidate.quote_symbol}",
                    "pair_address": candidate.pair_address,
                    "liquidity_usd": candidate.liquidity_usd,
                    "quote_status": "UNAVAILABLE",
                    "reason": f"{type(exc).__name__}: {exc}",
                })
            if len(seen_routes) >= 5:
                break
        quote_candidates.sort(key=lambda row: (
            row.get("route_spread_pct", float("inf")),
            -float(row.get("liquidity_usd", 0.0)),
        ))
        driver = Arena50LiveRoundDriver(
            observer, cached_data, quote_notional_usd=40.0,
            clock=time.time,
        )
        first = driver.preflight()
        candle_requests_after_first = cached_data.service.candle_client.request_count
        second = driver.preflight()
        candle_requests_after_second = cached_data.service.candle_client.request_count
        if candle_requests_after_second != candle_requests_after_first:
            raise SystemExit(
                "Cached 20-second preflight unexpectedly refetched GeckoTerminal candles"
            )
        if first.bots_evaluated != 50 or second.bots_evaluated != 50:
            raise SystemExit("Live snapshot did not evaluate all 50 competitors")
        if first.paper_trades_created or second.paper_trades_created:
            raise SystemExit("Read-only preflight unexpectedly created paper trades")

        selected = driver.selected_pair
        result["dexscreener"].update({
            "selected_chain": selected.chain_id,
            "selected_pair": selected.pair_address,
            "selected_symbol": first.symbol,
            "liquidity_usd": selected.liquidity_usd,
            "volume_24h_usd": selected.volume_24h_usd,
            "refresh_status": "PASS",
        })
        result["geckoterminal"] = {
            "status": "PASS",
            "candles_15m": first.candle_count_15m,
            "candles_1h": first.candle_count_1h,
            "candles_4h": first.candle_count_4h,
            "candle_token_side": first.candle_token,
            "candle_requests_first_tick": candle_requests_after_first,
            "candle_requests_second_tick": candle_requests_after_second,
            "cached_second_tick": "PASS",
        }
        result["quote_candidate_comparison"] = {
            "status": "DIAGNOSTIC_ONLY",
            "max_distinct_token_routes": 5,
            "candidates": quote_candidates,
            "note": (
                "Quotes are aggregated token routes, not pool-specific fills. "
                "This comparison does not change the selected market or execute trades."
            ),
        }
        result["oneinch"] = {
            "status": "PASS",
            "provider": first.quote_provider,
            "bid": first.quote_bid,
            "ask": first.quote_ask,
            "spread_pct": first.quote_spread_pct,
            "notional_usd": first.quote_notional_usd,
            "market_identity": "aggregated token route; not a specific DexScreener pool quote",
        }
        specs_by_id = {spec.bot_id: spec for spec in BOT_CATALOG}
        family_diagnostics = {}
        for decision in first.decisions:
            spec = specs_by_id[decision.bot_id]
            family = family_diagnostics.setdefault(spec.family, {
                "bots": 0, "buy_signals": 0, "hold_reasons": {},
                "buy_bot_ids": [], "raw_buys_before_spread_filter": 0,
                "raw_hold_reasons_before_spread_filter": {},
                "raw_buy_bot_ids_before_spread_filter": [],
            })
            family["bots"] += 1
            if decision.action == "BUY":
                family["buy_signals"] += 1
                family["buy_bot_ids"].append(decision.bot_id)
            else:
                reason = decision.reason
                family["hold_reasons"][reason] = (
                    family["hold_reasons"].get(reason, 0) + 1
                )
            if decision.raw_action_before_spread_filter == "BUY":
                family["raw_buys_before_spread_filter"] += 1
                family["raw_buy_bot_ids_before_spread_filter"].append(
                    decision.bot_id
                )
            else:
                raw_reason = decision.raw_reason_before_spread_filter
                family["raw_hold_reasons_before_spread_filter"][raw_reason] = (
                    family["raw_hold_reasons_before_spread_filter"].get(raw_reason, 0) + 1
                )
        result["strategy_preflight"] = {
            "status": "PASS",
            "bots_evaluated_each_tick": first.bots_evaluated,
            "first_tick_buy_signals": first.buy_signals,
            "second_tick_buy_signals": second.buy_signals,
            "family_diagnostics": family_diagnostics,
            "raw_strategy_buy_signals_before_spread_filter": sum(
                row["raw_buys_before_spread_filter"]
                for row in family_diagnostics.values()
            ),
            "spread_blocked_strategy_signals": sum(
                row["raw_buys_before_spread_filter"]
                for row in family_diagnostics.values()
            ) - first.buy_signals,
            "diagnostic_note": (
                "Spread-neutralized signals are counterfactual diagnostics only; "
                "they are never executed or counted as trades."
            ),
            "paper_trades_created": 0,
            "exchange_orders_sent": 0,
            "interpretation": (
                "A zero-signal result is a market/strategy observation, not a provider failure. "
                "No strategy conditions are weakened and no trades are forced."
            ),
        }
        result["market_snapshot"] = {
            "status": "PASS",
            "first_tick_observed_at_utc": first.observed_at_utc,
            "second_tick_observed_at_utc": second.observed_at_utc,
        }
    else:
        candle_client = GeckoTerminalClient()
        selected = None
        candles_15m = None
        rejected = []
        now = int(time.time())
        for pair in candidates[:5]:
            try:
                sample = candle_client.fetch_pool_ohlcv(
                    pair.chain_id, pair.pair_address, "minute", 15, 250, now
                )
            except GeckoTerminalError as exc:
                if "HTTP 404" not in str(exc):
                    raise
                rejected.append({"pair": pair.pair_address, "reason": str(exc)})
                continue
            if len(sample) < 201:
                rejected.append({
                    "pair": pair.pair_address,
                    "reason": f"only {len(sample)} completed 15m candles",
                })
                continue
            selected, candles_15m = pair, sample
            break
        if selected is None:
            raise SystemExit(
                "No candidate pool returned at least 201 completed GeckoTerminal 15m candles; "
                f"tried={json.dumps(rejected)}"
            )
        result["dexscreener"].update({
            "selected_chain": selected.chain_id,
            "selected_pair": selected.pair_address,
            "selected_symbol": f"{selected.base_symbol}/{selected.quote_symbol}",
        })
        result["geckoterminal"] = {
            "status": "PASS",
            "candles_15m": len(candles_15m),
            "latest_15m_candle_utc": candles_15m[-1].timestamp,
            "minimum_required_for_ema200": 201,
        }

    print(json.dumps(result, indent=2, sort_keys=True), flush=True)


if __name__ == "__main__":
    main()

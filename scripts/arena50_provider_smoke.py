"""Read-only ARENA 50 live provider smoke check; never sends orders."""
from __future__ import annotations

import json
import os
import time

from arena100.candles import (
    GeckoTerminalClient, GeckoTerminalError, gecko_network_for_dex_chain,
)
from arena100.market_data import MarketDiscovery, PairFilters
from arena50.catalog import BOT_CATALOG
from arena50.market import Arena50Market, TrackedPair
from arena50.paper import new_round_accounts
from arena50.signals import evaluate_competitors
from arena100.oneinch_quotes import oneinch_chain_id
from arena50.live_data import Arena50LiveMarketData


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
        try:
            gecko_network_for_dex_chain(pair.chain_id)
            if has_1inch_key:
                oneinch_chain_id(pair.chain_id)
        except ValueError:
            continue
        candidates.append(pair)
    candidates.sort(key=lambda item: (item.liquidity_usd, item.volume_24h_usd), reverse=True)
    if not candidates:
        raise SystemExit(
            "No eligible USDC pair has the required provider network mappings "
            f"(raw={discovery.raw_pair_count}, eligible={discovery.eligible_pair_count})."
        )

    now = int(time.time())
    selected = None
    bundle = None
    candles_15m = None
    rejected_pools = []
    if has_1inch_key:
        service = Arena50LiveMarketData()
        for pair in candidates[:10]:
            try:
                bundle = service.fetch(pair, now, 100.0)
                selected = pair
                break
            except GeckoTerminalError as exc:
                if "HTTP 404" not in str(exc):
                    raise
                rejected_pools.append({"pair": pair.pair_address, "reason": str(exc)})
        if bundle is None:
            raise SystemExit(
                "GeckoTerminal returned 404 for the first ten eligible candidate pools; "
                f"tried={json.dumps(rejected_pools)}"
            )
    else:
        candle_client = GeckoTerminalClient()
        for pair in candidates[:5]:
            try:
                sample = candle_client.fetch_pool_ohlcv(
                    pair.chain_id, pair.pair_address, "minute", 15, 250, now
                )
            except GeckoTerminalError as exc:
                if "HTTP 404" not in str(exc):
                    raise
                rejected_pools.append({"pair": pair.pair_address, "reason": str(exc)})
                continue
            if len(sample) < 201:
                rejected_pools.append({
                    "pair": pair.pair_address,
                    "reason": f"only {len(sample)} completed 15m candles",
                })
                continue
            selected, candles_15m = pair, sample
            break
        if selected is None:
            raise SystemExit(
                "No candidate pool returned at least 201 completed GeckoTerminal 15m candles; "
                f"tried={json.dumps(rejected_pools)}"
            )

    result = {
        "status": "PASS",
        "mode": "read_only_provider_smoke",
        "dexscreener": {
            "status": "PASS",
            "raw_pairs": discovery.raw_pair_count,
            "eligible_pairs": discovery.eligible_pair_count,
            "selected_chain": selected.chain_id,
            "selected_pair": selected.pair_address,
            "selected_symbol": f"{selected.base_symbol}/{selected.quote_symbol}",
            "liquidity_usd": selected.liquidity_usd,
            "volume_24h_usd": selected.volume_24h_usd,
        },
        "geckoterminal": {},
        "oneinch": {"status": "NOT_TESTED", "reason": "ONEINCH_API_KEY is not configured"},
        "fallback_pools_rejected": rejected_pools,
        "orders_sent": 0,
    }

    if bundle is not None:
        # Exercise the 20-second tracked-pair refresh path used by a round.
        observer = Arena50Market(interval_seconds=20)
        observer.set_tracked_pairs([
            TrackedPair(selected.chain_id, selected.pair_address)
        ])
        refreshed = observer.refresh()
        if len(refreshed) != 1:
            raise SystemExit("DexScreener tracked-pair refresh did not return exactly one observation")
        refreshed_pair = refreshed[0]
        if (refreshed_pair.chain_id != selected.chain_id
                or refreshed_pair.pair_address.lower() != selected.pair_address.lower()):
            raise SystemExit("DexScreener refresh returned a different pair identity")

        # Evaluate the real snapshot across all 50 bots without paper trades.
        accounts = new_round_accounts([spec.bot_id for spec in BOT_CATALOG], "R2a")
        decisions = evaluate_competitors(bundle.symbol, bundle.snapshot, accounts)
        if len(decisions) != 50 or len({row.bot_id for row in decisions}) != 50:
            raise SystemExit("Live snapshot did not produce exactly 50 unique bot decisions")
        if any(account.trades or account.positions for account in accounts.values()):
            raise SystemExit("Read-only smoke check unexpectedly changed paper accounts")

        result["dexscreener_refresh"] = {
            "status": "PASS",
            "observations": len(refreshed),
            "pair_identity_match": True,
            "price_usd": refreshed_pair.price_usd,
            "observed_at": refreshed_pair.observed_at,
        }
        result["strategy_preflight"] = {
            "status": "PASS",
            "bots_evaluated": len(decisions),
            "buy_signals": sum(row.action == "BUY" for row in decisions),
            "hold_signals": sum(row.action == "HOLD" for row in decisions),
            "paper_trades_created": 0,
        }
        result["geckoterminal"] = {
            "status": "PASS",
            "candles_15m": len(bundle.candles_15m),
            "candles_1h": len(bundle.candles_1h),
            "candles_4h": len(bundle.candles_4h),
            "candle_token_side": bundle.candle_token,
            "latest_15m_candle_utc": bundle.candles_15m[-1].timestamp,
        }
        result["oneinch"] = {
            "status": "PASS",
            "provider": bundle.quote.provider,
            "quote_age_seconds": int(time.time()) - bundle.quote.observed_at_seconds,
            "bid": bundle.quote.bid_price,
            "ask": bundle.quote.ask_price,
            "spread_pct": bundle.quote.spread_pct,
            "notional_usd": bundle.quote.notional_usd,
            "market_identity": "aggregated token route; not a specific DexScreener pool quote",
        }
        result["market_snapshot"] = {
            "status": "PASS",
            "close": bundle.snapshot.close,
            "spread_pct": bundle.snapshot.spread_pct,
        }
    else:
        result["geckoterminal"] = {
            "status": "PASS",
            "candles_15m": len(candles_15m),
            "latest_15m_candle_utc": candles_15m[-1].timestamp,
            "minimum_required_for_ema200": 201,
        }

    print(json.dumps(result, indent=2, sort_keys=True), flush=True)


if __name__ == "__main__":
    main()

"""Read-only ARENA 50 provider smoke check.

DexScreener discovery and GeckoTerminal completed candles are checked without
credentials. If ONEINCH_API_KEY is configured, the full three-timeframe and
two-sided aggregated 1inch route quote path is checked too. No orders are sent.
"""
from __future__ import annotations

import json
import os
import time

from arena100.candles import GeckoTerminalClient, gecko_network_for_dex_chain
from arena100.market_data import MarketDiscovery, PairFilters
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
        queries=("USDC",),
        max_token_expansions=0,
    ).collect()

    candidates = []
    for pair in discovery.observations:
        if pair.quote_symbol.upper() != "USDC":
            continue
        try:
            gecko_network_for_dex_chain(pair.chain_id)
        except ValueError:
            continue
        if os.environ.get("ONEINCH_API_KEY", "").strip():
            try:
                oneinch_chain_id(pair.chain_id)
            except ValueError:
                continue
        candidates.append(pair)
    if not candidates:
        raise SystemExit(
            "No eligible USDC pair with a verified GeckoTerminal mapping and, when "
            "1inch credentials are present, a supported 1inch chain mapping "
            f"(raw={discovery.raw_pair_count}, eligible={discovery.eligible_pair_count})."
        )

    pair = max(candidates, key=lambda item: (item.liquidity_usd, item.volume_24h_usd))
    now = int(time.time())
    result = {
        "status": "PASS",
        "mode": "read_only_provider_smoke",
        "dexscreener": {
            "status": "PASS",
            "raw_pairs": discovery.raw_pair_count,
            "eligible_pairs": discovery.eligible_pair_count,
            "selected_chain": pair.chain_id,
            "selected_pair": pair.pair_address,
            "selected_symbol": f"{pair.base_symbol}/{pair.quote_symbol}",
            "liquidity_usd": pair.liquidity_usd,
            "volume_24h_usd": pair.volume_24h_usd,
        },
        "geckoterminal": {},
        "oneinch": {"status": "NOT_TESTED", "reason": "ONEINCH_API_KEY is not configured"},
        "orders_sent": 0,
    }

    if os.environ.get("ONEINCH_API_KEY", "").strip():
        bundle = Arena50LiveMarketData().fetch(pair, now, 100.0)
        result["geckoterminal"] = {
            "status": "PASS",
            "candles_15m": len(bundle.candles_15m),
            "candles_1h": len(bundle.candles_1h),
            "candles_4h": len(bundle.candles_4h),
            "latest_15m_candle_utc": bundle.candles_15m[-1].timestamp,
        }
        result["oneinch"] = {
            "status": "PASS",
            "provider": bundle.quote.provider,
            "quote_age_seconds": now - bundle.quote.observed_at_seconds,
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
        candles = GeckoTerminalClient().fetch_pool_ohlcv(
            pair.chain_id, pair.pair_address, "minute", 15, 250, now
        )
        if len(candles) < 201:
            raise SystemExit(
                f"GeckoTerminal returned only {len(candles)} completed 15m candles; "
                "at least 201 are required for EMA200."
            )
        result["geckoterminal"] = {
            "status": "PASS",
            "candles_15m": len(candles),
            "latest_15m_candle_utc": candles[-1].timestamp,
            "minimum_required_for_ema200": 201,
        }

    print(json.dumps(result, indent=2, sort_keys=True), flush=True)


if __name__ == "__main__":
    main()

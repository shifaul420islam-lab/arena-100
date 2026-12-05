"""Read-only ARENA 50 live provider smoke check; never sends orders."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

from arena100.candles import (
    GeckoTerminalClient, GeckoTerminalError, gecko_network_for_dex_chain,
)
from arena100.market_data import MarketDiscovery, PairFilters, DISCOVERY_QUERIES
from arena100.oneinch_quotes import OneInchQuoteError, oneinch_chain_id
from arena50.live_data import Arena50CachedLiveMarketData, Arena50LiveMarketData
from arena50.live_round import Arena50LiveRoundDriver
from arena50.catalog import BOT_CATALOG
from arena50.market import Arena50Market, STABLE_BASE_SYMBOLS


def write_audit_report(result: dict[str, Any], output_path: str | Path) -> None:
    """Write a machine-readable audit JSON document with a normal trailing newline."""
    destination = Path(output_path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(
        json.dumps(result, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )



def annotate_market_selection_with_entry_snapshot(
    market_selection: dict[str, Any], entry_report: Any
) -> dict[str, Any]:
    """Separate discovery-time candidate quotes from the fresh entry quote."""
    market_selection.update({
        "candidate_quote_role": (
            "Discovery-time quote used only to rank candidate markets; "
            "it is not the fresh quote used for bot entry decisions."
        ),
        "candidate_selection_spread_pct": market_selection.get("selected_spread_pct"),
        "candidate_selection_spread_eligible_bots": market_selection.get(
            "selected_spread_eligible_bots", 0
        ),
        "entry_snapshot_spread_pct": entry_report.quote_spread_pct,
        "entry_snapshot_spread_eligible_bots": entry_report.spread_eligible_bots,
        "entry_snapshot_quote_matches_candidate_quote": (
            market_selection.get("selected_spread_pct") == entry_report.quote_spread_pct
        ),
        "entry_snapshot_interpretation": (
            "Only entry_snapshot_spread_pct and entry_snapshot_spread_eligible_bots "
            "represent the fresh quote and spread gate used to evaluate the 50 bots."
        ),
    })
    return market_selection

def build_fresh_candidate_quote_diagnostics(
    quote_callable: Any, pairs: list[Any], now_seconds: int,
    notional_usd: float = 40.0,
) -> dict[str, Any]:
    """Requote the bounded discovery shortlist at the fixed entry size."""
    rows = []
    for pair in pairs:
        try:
            quote = quote_callable(pair, now_seconds, notional_usd)
        except OneInchQuoteError as exc:
            message = str(exc)
            # Transient provider failures must fail smoke, not look like bad routes.
            if any(marker in message.lower() for marker in (
                "http 429", "http 5", "timed out", "timeout",
                "urlopen error", "quote request failed",
            )):
                raise
            rows.append({
                "chain_id": str(pair.chain_id),
                "base_symbol": str(pair.base_symbol),
                "pair_address": str(pair.pair_address),
                "quote_status": "INVALID",
                "reason": message,
            })
            continue
        eligible = [
            spec.bot_id for spec in BOT_CATALOG
            if quote.spread_pct <= float(spec.parameters["spread_ceiling_pct"])
        ]
        rows.append({
            "chain_id": str(pair.chain_id),
            "base_symbol": str(pair.base_symbol),
            "pair_address": str(pair.pair_address),
            "quote_status": "VALID",
            "spread_pct": float(quote.spread_pct),
            "spread_eligible_bot_count": len(eligible),
            "spread_eligible_bot_ids": eligible,
            "observed_at_seconds": int(quote.observed_at_seconds),
            "notional_usd": float(quote.notional_usd),
        })
    valid = [row for row in rows if row["quote_status"] == "VALID"]
    best = min(valid, key=lambda row: row["spread_pct"]) if valid else None
    return {
        "status": "PARTIAL" if len(valid) != len(rows) else "PASS",
        "purpose": (
            "Fresh read-only $40 two-sided quote scan across the same bounded "
            "discovery shortlist; diagnostic only, never an order or gate override."
        ),
        "notional_usd": notional_usd,
        "candidate_count": len(rows),
        "valid_quote_count": len(valid),
        "invalid_quote_count": len(rows) - len(valid),
        "markets_at_or_below_0_29_pct": sum(
            row["spread_pct"] <= 0.29 for row in valid
        ),
        "best_market": best,
        "markets": rows,
    }


def build_notional_spread_diagnostics(
    quote_callable: Any, pairs: list[Any], now_seconds: int,
    notionals: tuple[float, ...] = (5.0, 10.0, 20.0, 40.0),
) -> dict[str, Any]:
    """Compare read-only executable quote costs across active markets and sizes."""
    markets = []
    for pair in pairs:
        rows = []
        invalid_quotes = 0
        for notional in notionals:
            try:
                quote = quote_callable(pair, now_seconds, notional)
            except OneInchQuoteError as exc:
                invalid_quotes += 1
                rows.append({
                    "notional_usd": notional,
                    "quote_status": "INVALID",
                    "reason": str(exc),
                })
                continue
            quantity = notional / quote.ask_price
            round_trip_proceeds = quantity * quote.bid_price
            rows.append({
                "notional_usd": notional,
                "bid_price": quote.bid_price,
                "ask_price": quote.ask_price,
                "spread_pct": quote.spread_pct,
                "same_quantity_round_trip_proceeds_usd": round_trip_proceeds,
                "same_quantity_round_trip_cost_pct": (
                    (notional - round_trip_proceeds) / notional * 100.0
                ),
                "spread_ceiling_eligible_bots": sum(
                    1 for spec in BOT_CATALOG
                    if quote.spread_pct <= float(spec.parameters["spread_ceiling_pct"])
                ),
                "route_diagnostics": getattr(quote, "route_diagnostics", None),
            })
        markets.append({
            "chain_id": pair.chain_id,
            "base_symbol": pair.base_symbol,
            "pool_quote_symbol": pair.quote_symbol,
            "pair_address": pair.pair_address,
            "invalid_quote_count": invalid_quotes,
            "valid_quote_count": len(rows) - invalid_quotes,
            "rows": rows,
        })
    return {
        "status": "PARTIAL" if any(market["invalid_quote_count"] for market in markets) else "PASS",
        "purpose": (
            "Read-only quote-size sensitivity across active candidate markets. "
            "It does not change the fixed $40 entry-gate notional, bot spread "
            "ceilings, or execution rules."
        ),
        "network_gas_included": False,
        "markets_tested": len(markets),
        "markets": markets,
    }



def build_route_complexity_diagnostics(
    quote_callable: Any, pairs: list[Any], now_seconds: int,
    notional_usd: float = 40.0, levels: tuple[int, ...] = (1, 2, 3),
) -> dict[str, Any]:
    """Compare read-only 1inch route-search complexity settings at the fixed $40 size."""
    markets = []
    for pair in pairs:
        rows = []
        invalid_quotes = 0
        for level in levels:
            try:
                quote = quote_callable(
                    pair, now_seconds, notional_usd,
                    {"complexityLevel": level},
                )
            except OneInchQuoteError as exc:
                invalid_quotes += 1
                rows.append({
                    "complexity_level": level,
                    "quote_status": "INVALID",
                    "reason": str(exc),
                })
                continue
            rows.append({
                "complexity_level": level,
                "quote_status": "VALID",
                "bid_price": quote.bid_price,
                "ask_price": quote.ask_price,
                "spread_pct": quote.spread_pct,
                "route_diagnostics": quote.route_diagnostics,
            })
        valid_rows = [row for row in rows if row["quote_status"] == "VALID"]
        best = min(valid_rows, key=lambda row: row["spread_pct"]) if valid_rows else None
        markets.append({
            "chain_id": pair.chain_id,
            "base_symbol": pair.base_symbol,
            "pair_address": pair.pair_address,
            "invalid_quote_count": invalid_quotes,
            "valid_quote_count": len(valid_rows),
            "rows": rows,
            "best_complexity_level": best["complexity_level"] if best else None,
            "best_spread_pct": best["spread_pct"] if best else None,
        })
    return {
        "status": "PARTIAL" if any(market["invalid_quote_count"] for market in markets) else "PASS",
        "purpose": (
            "Read-only comparison of documented 1inch complexityLevel values. "
            "No production route setting, spread ceiling, notional, or trading rule is changed."
        ),
        "notional_usd": notional_usd,
        "levels_tested": list(levels),
        "best_market": min(
            (market for market in markets if market["best_spread_pct"] is not None),
            key=lambda row: row["best_spread_pct"],
            default=None,
        ),
        "markets": markets,
    }


def build_discovery_coverage_diagnostics(observations: list[Any]) -> dict[str, Any]:
    """Explain how eligible DexScreener pools narrow to provider-supported markets."""
    quote_counts: dict[str, int] = {}
    chain_counts: dict[str, int] = {}
    unsupported_gecko: dict[str, int] = {}
    unsupported_oneinch: dict[str, int] = {}
    stable_base_excluded = 0
    gecko_supported = 0
    both_supported = 0
    both_supported_usdc = 0
    for pair in observations:
        quote = str(pair.quote_symbol).upper()
        chain = str(pair.chain_id).lower()
        quote_counts[quote] = quote_counts.get(quote, 0) + 1
        chain_counts[chain] = chain_counts.get(chain, 0) + 1
        if str(pair.base_symbol).upper() in STABLE_BASE_SYMBOLS:
            stable_base_excluded += 1
            continue
        try:
            gecko_network_for_dex_chain(chain)
            gecko_supported += 1
        except ValueError:
            unsupported_gecko[chain] = unsupported_gecko.get(chain, 0) + 1
            continue
        try:
            oneinch_chain_id(chain)
        except ValueError:
            unsupported_oneinch[chain] = unsupported_oneinch.get(chain, 0) + 1
            continue
        both_supported += 1
        if quote == "USDC":
            both_supported_usdc += 1
    return {
        "eligible_observation_count": len(observations),
        "quote_symbol_counts_before_provider_filter": dict(sorted(quote_counts.items())),
        "chain_counts_before_provider_filter": dict(sorted(chain_counts.items())),
        "stable_base_pairs_excluded": stable_base_excluded,
        "gecko_supported_non_stable_pairs": gecko_supported,
        "both_provider_supported_non_stable_pairs": both_supported,
        "both_provider_supported_usdc_pairs": both_supported_usdc,
        "unsupported_gecko_chain_counts": dict(sorted(unsupported_gecko.items())),
        "unsupported_oneinch_chain_counts": dict(sorted(unsupported_oneinch.items())),
    }


def _supports_gecko(chain_id: str) -> bool:
    try:
        gecko_network_for_dex_chain(chain_id)
        return True
    except ValueError:
        return False


def _supports_oneinch(chain_id: str) -> bool:
    try:
        oneinch_chain_id(chain_id)
        return True
    except ValueError:
        return False


def main() -> None:
    discovery = MarketDiscovery(
        filters=PairFilters(
            min_liquidity_usd=25_000,
            min_volume_24h_usd=10_000,
            min_h1_transactions=1,
            min_pair_age_minutes=60,
            require_stable_quote=False,
        ),
        # Do not hard-code coin tickers. Expand DexScreener's rolling
        # profile/boost token feeds into the broad available pool universe.
        # Search by quote asset only; base-coin selection remains unrestricted.
        # Generic discovery seeds only; results are not restricted by base ticker.
        queries=DISCOVERY_QUERIES,
        max_token_expansions=250,
    ).collect()

    has_1inch_key = bool(os.environ.get("ONEINCH_API_KEY", "").strip())
    discovery_coverage = build_discovery_coverage_diagnostics(discovery.observations)
    candidates = []
    for pair in discovery.observations:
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
        quote_symbols = sorted({
            str(pair.quote_symbol).upper()
            for pair in discovery.observations
        })
        chains = sorted({str(pair.chain_id) for pair in discovery.observations})
        eligible_market_matrix = [
            {
                "chain": str(pair.chain_id),
                "base": str(pair.base_symbol),
                "quote": str(pair.quote_symbol),
                "gecko_supported": _supports_gecko(pair.chain_id),
                "oneinch_supported": _supports_oneinch(pair.chain_id),
            }
            for pair in discovery.observations
        ]
        raise SystemExit(
            "No eligible pool has both provider network mappings and a canonical USDC route; "
            f"raw={discovery.raw_pair_count}, eligible={discovery.eligible_pair_count}, "
            f"eligible_quote_symbols={quote_symbols}, eligible_chains={chains}, "
            f"eligible_markets={eligible_market_matrix}."
        )

    result = {
        "status": "PASS",
        "mode": "read_only_provider_smoke",
        "discovery_coverage": discovery_coverage,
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
        driver = Arena50LiveRoundDriver(
            observer, cached_data, quote_notional_usd=40.0,
            max_active_markets=8,
            max_candle_probe_candidates=8,
            clock=time.time,
        )
        first = driver.preflight()
        # Capture diagnostics from the same first snapshot used by the bot decisions
        # and entry-readiness fields below. The second preflight is only a cache check.
        result["market_selection"] = annotate_market_selection_with_entry_snapshot(
            driver.market_selection_diagnostics, first
        )
        # Recheck every valid member of the same bounded shortlist after
        # the active-market snapshot; this is diagnostic only.
        candidate_addresses = {
            str(row.get("pair_address", "")).lower()
            for row in driver.market_selection_diagnostics.get("candidate_quotes", [])
        }
        shortlist_pairs = [
            pair for pair in candidates
            if str(pair.pair_address).lower() in candidate_addresses
        ]
        result["fresh_candidate_quote_scan"] = build_fresh_candidate_quote_diagnostics(
            cached_data.quote, shortlist_pairs, int(time.time()), 40.0
        )
        candle_requests_after_first = cached_data.service.candle_client.request_count
        second = driver.preflight()
        # Selection diagnostics include quote ranking and candle reconciliation.
        # This is still a read-only preflight; no orders or paper trades are produced.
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
            "selected_symbol": f"{selected.base_symbol}/{selected.quote_symbol}",
            "active_market_count": len(driver.selected_pairs),
            "active_market_universe": [
                {
                    "chain_id": pair.chain_id,
                    "pair_address": pair.pair_address,
                    "symbol": f"{pair.base_symbol}/{pair.quote_symbol}",
                }
                for pair in driver.selected_pairs
            ],
            "liquidity_usd": selected.liquidity_usd,
            "volume_24h_usd": selected.volume_24h_usd,
            "refresh_status": "PASS",
            "market_universe_status": (
                "PASS" if len(driver.selected_pairs) > 1
                else "SINGLE_ELIGIBLE_MARKET"
            ),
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
        result["notional_spread_diagnostic"] = build_notional_spread_diagnostics(
            cached_data.quote, list(driver.selected_pairs), int(time.time())
        )
        result["route_complexity_diagnostic"] = build_route_complexity_diagnostics(
            cached_data.quote, list(driver.selected_pairs), int(time.time())
        )
        # Exercise the same read-only fee path used by every live paper tick
        # and final settlement. Missing/stale gas or USD price data fails smoke.
        fee_bundles, fee_observed_at = driver._fetch_common_bundles()
        fee_map = driver.network_fees_for_bundles(
            fee_bundles, int(time.time())
        )
        if set(fee_map) != {bundle.symbol for bundle in fee_bundles}:
            raise SystemExit("Network-fee smoke did not cover every active market")
        result["network_fee_diagnostics"] = {
            "status": "PASS",
            "source": "1inch Gas Price v1.6 + Spot Price v1.1 native-wei ratio anchored to verified USDC",
            "observed_at_utc": fee_observed_at,
            "cache_max_age_seconds": 20,
            "markets": [
                {
                    "symbol": bundle.symbol,
                    "chain_id": bundle.quote.chain_id,
                    "buy_network_fee_usd": fee_map[bundle.symbol]["buy"],
                    "sell_network_fee_usd": fee_map[bundle.symbol]["sell"],
                    "route_gas_units": {
                        "buy": bundle.quote.route_diagnostics["ask"]["gas"],
                        "sell": bundle.quote.route_diagnostics["bid"]["gas"],
                    },
                }
                for bundle in fee_bundles
            ],
            "note": "Modeled network fees are charged once per simulated paper transaction; no real transactions are sent.",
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
        market_spread_gates = {}
        for row in first.decisions:
            gate = market_spread_gates.setdefault(row.selected_market_symbol, {
                "spread_pct": row.spread_pct,
                "eligible_bot_ids": set(),
                "raw_buy_bot_ids": set(),
                "spread_blocked_raw_buy_bot_ids": set(),
            })
            if row.spread_passed:
                gate["eligible_bot_ids"].add(row.bot_id)
            if row.raw_action_before_spread_filter == "BUY":
                gate["raw_buy_bot_ids"].add(row.bot_id)
                if not row.spread_passed:
                    gate["spread_blocked_raw_buy_bot_ids"].add(row.bot_id)
        serialized_market_spread_gates = [
            {
                "symbol": symbol,
                "spread_pct": gate["spread_pct"],
                "eligible_bot_count": len(gate["eligible_bot_ids"]),
                "eligible_bot_ids": sorted(gate["eligible_bot_ids"]),
                "raw_buy_bot_count": len(gate["raw_buy_bot_ids"]),
                "spread_blocked_raw_buy_bot_ids": sorted(gate["spread_blocked_raw_buy_bot_ids"]),
            }
            for symbol, gate in sorted(market_spread_gates.items())
        ]
        result["strategy_preflight"] = {
            "status": "PASS",
            "bots_evaluated_each_tick": first.bots_evaluated,
            "first_tick_buy_signals": first.buy_signals,
            "second_tick_buy_signals": second.buy_signals,
            "family_diagnostics": family_diagnostics,
            "market_spread_gates": serialized_market_spread_gates,
            "bot_decisions": [
                {
                    "bot_id": row.bot_id,
                    "bot_name": row.bot_name,
                    "family": row.family,
                    "variant": row.variant,
                    "entry_rule": row.entry_rule,
                    "parameters": row.parameters,
                    "risk_per_trade_pct": row.risk_per_trade_pct,
                    "max_position_pct": row.max_position_pct,
                    "spread_pct": row.spread_pct,
                    "spread_ceiling_pct": row.spread_ceiling_pct,
                    "spread_passed": row.spread_passed,
                    "actual_decision": {"action": row.action, "reason": row.reason},
                    "counterfactual_without_spread": {
                        "action": row.raw_action_before_spread_filter,
                        "reason": row.raw_reason_before_spread_filter,
                    },
                }
                for row in first.decisions
            ],
            "spread_gate": {
                "status": "PASS" if first.spread_eligible_bots else "BLOCKED",
                "eligible_bots": first.spread_eligible_bots,
                "eligible_bot_market_pairs": sum(row.spread_passed for row in first.decisions),
                "raw_buy_signals_before_spread": first.raw_buy_signals_before_spread,
                "raw_buy_signals_blocked_by_spread": first.spread_blocked_raw_buy_signals,
                "quote_spread_pct": first.quote_spread_pct,
                "eligible_bot_ids": sorted({
                    row.bot_id for row in first.decisions if row.spread_passed
                }),
                "blocked_bot_ids": sorted({
                    row.bot_id for row in first.decisions
                    if not any(
                        other.bot_id == row.bot_id and other.spread_passed
                        for other in first.decisions
                    )
                }),
            },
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
        eligible_bot_market_pairs = sum(row.spread_passed for row in first.decisions)
        selected_symbol = f"{selected.base_symbol}/{selected.quote_symbol}"
        selected_market_gate = next(
            (gate for gate in serialized_market_spread_gates
             if gate["symbol"] == selected_symbol),
            None,
        )
        result["entry_readiness"] = {
            "status": (
                "MARKET_ENTRY_AVAILABLE" if eligible_bot_market_pairs > 0
                else "BLOCKED_NO_SPREAD_ELIGIBLE_BOT_MARKET_PAIRS"
            ),
            "bots_evaluated": first.bots_evaluated,
            "spread_eligible_bots_across_universe": first.spread_eligible_bots,
            "eligible_bot_market_pairs": eligible_bot_market_pairs,
            "selected_market_symbol": selected_symbol,
            "selected_market_spread_pct": (
                selected_market_gate["spread_pct"] if selected_market_gate else None
            ),
            "selected_market_eligible_bot_count": (
                selected_market_gate["eligible_bot_count"] if selected_market_gate else 0
            ),
            "maximum_bot_spread_ceiling_pct": max(
                row.spread_ceiling_pct for row in first.decisions
            ),
            "raw_buy_signals_blocked_by_spread": first.spread_blocked_raw_buy_signals,
            "paper_trades_created": 0,
            "exchange_orders_sent": 0,
            "note": (
                "This is only the live entry-gate status, not official tournament "
                "authorization. R1g seed verification and explicit paper-round "
                "authorization remain separate requirements."
            ),
        }
        result["market_snapshot"] = {
            "status": "PASS",
            "first_tick_observed_at_utc": first.observed_at_utc,
            "second_tick_observed_at_utc": second.observed_at_utc,
            "indicators": first.snapshot_diagnostics,
            "interpretation": (
                "Indicators are the exact shared market snapshot evaluated by all 50 bots."
            ),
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

    result["generated_at_utc"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    output_path = os.environ.get("ARENA50_AUDIT_OUTPUT", "").strip()
    if output_path:
        write_audit_report(result, output_path)
    print(json.dumps(result, indent=2, sort_keys=True), flush=True)


if __name__ == "__main__":
    main()

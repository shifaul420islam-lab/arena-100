"""Fail-closed live-data preflight and explicitly gated paper-tick adapter.

Read-only preflight reports the primary candidate from a bounded universe of liquid,
supported USD-pegged markets. Each paper tick evaluates all 50 competitors across
the full active universe, then lets each bot independently decide on every active market.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
from typing import Any, Callable
import time

from arena100.candles import gecko_network_for_dex_chain
from arena100.market_data import PairFilters, DISCOVERY_QUERIES
from arena100.oneinch_quotes import OneInchQuoteError, oneinch_chain_id
from arena100.strategies import evaluate_entry

from .catalog import BOT_CATALOG
from .seeding import load_r1g_seed_file
from .checkpoint import save_checkpoint
from .market import Arena50Market, TrackedPair, STABLE_BASE_SYMBOLS
from .round_runner import Arena50RoundSession
from .manager import _market_strength
from .live_data import CandleQuoteMismatchError
from .gecko import GeckoTerminalError


# Probe a broader liquidity-ranked sample before choosing the tightest
# reconciled executable route. This remains bounded to control provider load; it does not relax any spread gate.
MAX_EXECUTABLE_MARKET_CANDIDATES = 96
MAX_CANDLE_PROBE_CANDIDATES = 8
MAX_ACTIVE_MARKET_UNIVERSE = 8


@dataclass(frozen=True)
class StrategyPreflight:
    bot_id: str
    bot_name: str
    family: str
    variant: int
    entry_rule: str
    parameters: dict[str, float]
    risk_per_trade_pct: float
    max_position_pct: float
    spread_ceiling_pct: float
    spread_pct: float
    spread_passed: bool
    action: str
    reason: str
    reference_price: float
    raw_action_before_spread_filter: str
    raw_reason_before_spread_filter: str
    selected_market_symbol: str = ""


@dataclass(frozen=True)
class LivePreflightReport:
    observed_at_utc: str
    symbol: str
    chain_id: str
    dex_pair_address: str
    quote_market_id: str
    quote_provider: str
    quote_notional_usd: float
    quote_bid: float
    quote_ask: float
    quote_spread_pct: float
    candle_token: str
    candle_count_15m: int
    candle_count_1h: int
    candle_count_4h: int
    bots_evaluated: int
    buy_signals: int
    hold_signals: int
    spread_eligible_bots: int
    raw_buy_signals_before_spread: int
    spread_blocked_raw_buy_signals: int
    paper_trades_created: int
    exchange_orders_sent: int
    snapshot_diagnostics: dict[str, float]
    decisions: tuple[StrategyPreflight, ...]


class Arena50LiveRoundDriver:
    """Bounded multi-market 20-second adapter with independent bot selection.

    Each bot evaluates the supplied market universe and receives one decision.
    Open positions remain attached to their own chain/token identity.
    """

    def __init__(
        self,
        market: Arena50Market,
        live_data: Any,
        session: Arena50RoundSession | None = None,
        *,
        quote_notional_usd: float = 40.0,
        official_bracket_confirmed: bool = False,
        seed_artifact_path: str | None = None,
        r1g_ranking_run_confirmed: bool = False,
        paper_enabled: bool = False,
        checkpoint_path: str | None = None,
        max_active_markets: int = MAX_ACTIVE_MARKET_UNIVERSE,
        max_candle_probe_candidates: int = MAX_CANDLE_PROBE_CANDIDATES,
        clock: Callable[[], float] = time.time,
    ):
        if quote_notional_usd != 40.0:
            raise ValueError("ARENA 50 reference quote size is fixed at $40")
        self.market = market
        self.live_data = live_data
        self.session = session
        self.quote_notional_usd = quote_notional_usd
        self.official_bracket_confirmed = bool(official_bracket_confirmed)
        self.r1g_ranking_run_confirmed = bool(r1g_ranking_run_confirmed)
        self.opening_bracket = None
        if self.r1g_ranking_run_confirmed and (
            (self.session is not None and self.session.round_id != "R1g")
            or self.official_bracket_confirmed or seed_artifact_path is not None
        ):
            raise RuntimeError("R1g ranking mode requires an unseeded R1g session and no knockout authorization")
        if self.official_bracket_confirmed:
            if seed_artifact_path is None:
                raise RuntimeError("R1g seed artifact is not loaded; paper round remains blocked")
            try:
                self.seed_artifact = load_r1g_seed_file(seed_artifact_path)
                self.opening_bracket = self.seed_artifact["bracket"]
                if self.session is not None:
                    self.session.seed_identity = {
                        "source_round": self.seed_artifact["source_round"],
                        "source_artifact": self.seed_artifact["source_artifact"],
                        "ranking_sha256": self.seed_artifact["ranking_sha256"],
                        "source_file": self.seed_artifact["source_file"],
                        "source_file_sha256": self.seed_artifact["source_file_sha256"],
                        "seeded_bot_ids": list(self.seed_artifact["seeded_bot_ids"]),
                    }
            except (OSError, TypeError, ValueError) as exc:
                raise RuntimeError(f"R1g seed artifact is invalid; paper round remains blocked: {exc}") from exc
        self.paper_enabled = paper_enabled
        if not 1 <= max_active_markets <= MAX_ACTIVE_MARKET_UNIVERSE:
            raise ValueError("max_active_markets must be between 1 and the engine safety cap")
        if not 1 <= max_candle_probe_candidates <= MAX_CANDLE_PROBE_CANDIDATES:
            raise ValueError("max_candle_probe_candidates exceeds the provider safety cap")
        self.max_active_markets = max_active_markets
        self.max_candle_probe_candidates = max_candle_probe_candidates
        self.checkpoint_path = checkpoint_path
        self.last_preflight_report: LivePreflightReport | None = None
        self.clock = clock
        self._last_final_quote_reselection_seconds: int | None = None
        self.selected_pair: Any | None = None
        self.selected_pairs: list[Any] = []
        self.last_bundle_quote_rejections: list[dict[str, str]] = []
        self.market_selection_diagnostics: dict[str, Any] = {
            "status": "NOT_RUN",
            "candidate_probe_limit": MAX_EXECUTABLE_MARKET_CANDIDATES,
            "candidates_probed": 0,
            "selected_pair": None,
            "rejected_candidates": [],
        }

    def attach_r1g_session(self, session: Arena50RoundSession, checkpoint_path: str | None = None) -> None:
        """Attach the newly created R1g session after the live entry preflight passes."""
        if not self.r1g_ranking_run_confirmed or self.official_bracket_confirmed:
            raise RuntimeError("R1g ranking mode was not explicitly authorized")
        if self.session is not None:
            raise RuntimeError("A round session is already attached")
        if session.round_id != "R1g" or session.seed_identity is not None:
            raise RuntimeError("R1g ranking requires a fresh unseeded R1g session")
        if (self.last_preflight_report is None
                or self.last_preflight_report.spread_eligible_bots < 1):
            raise RuntimeError("R1g session cannot start before a live preflight passes the spread gate")
        self.session = session
        self.checkpoint_path = checkpoint_path

    def discover_and_select(self) -> Any:
        if not self.market.discovered_pairs:
            self.market.discover(
                # The execution adapter independently quotes every base token
                # against verified canonical USDC. The DexScreener pool quote
                # asset is only a discovery/candle source, not the execution
                # quote; retain it and reconcile its USD price to 1inch below.
                filters=PairFilters(require_stable_quote=False),
                queries=DISCOVERY_QUERIES,
            )
        candidates = []
        quote_symbol_counts: dict[str, int] = {}
        usdc_candidates_before_chain_filter = 0
        supported_usdc_candidates = 0
        unsupported_candidate_chain_counts: dict[str, int] = {}
        unsupported_usdc_chain_counts: dict[str, int] = {}
        for pair in self.market.discovered_pairs:
            quote_symbol = str(pair.quote_symbol).upper()
            quote_symbol_counts[quote_symbol] = quote_symbol_counts.get(quote_symbol, 0) + 1
            if quote_symbol == "USDC" and str(pair.base_symbol).upper() not in STABLE_BASE_SYMBOLS:
                usdc_candidates_before_chain_filter += 1
            if str(pair.base_symbol).upper() in STABLE_BASE_SYMBOLS:
                continue
            # The live adapter obtains a verified USDC executable quote for
            # every base token, even when DexScreener discovered it in a
            # different pool quote asset. A strict <=10% USD price-gap check,
            # executable two-sided quote, and candle reconciliation remain
            # mandatory before a market can enter the active universe.
            try:
                gecko_network_for_dex_chain(pair.chain_id)
                oneinch_chain_id(pair.chain_id)
            except (KeyError, ValueError):
                chain = str(pair.chain_id).lower()
                unsupported_candidate_chain_counts[chain] = (
                    unsupported_candidate_chain_counts.get(chain, 0) + 1
                )
                if quote_symbol == "USDC":
                    unsupported_usdc_chain_counts[chain] = (
                        unsupported_usdc_chain_counts.get(chain, 0) + 1
                    )
                continue
            if quote_symbol == "USDC":
                supported_usdc_candidates += 1
            candidates.append(pair)
        discovery_diagnostics = {
            "discovered_pair_count": len(self.market.discovered_pairs),
            "quote_symbol_counts": dict(sorted(quote_symbol_counts.items())),
            "non_stable_base_usdc_pairs_before_chain_filter": usdc_candidates_before_chain_filter,
            "supported_usdc_candidates": supported_usdc_candidates,
            "supported_provider_candidates_any_quote": len(candidates),
            "unsupported_candidate_chain_counts": dict(sorted(unsupported_candidate_chain_counts.items())),
            "unsupported_usdc_chain_counts": dict(sorted(unsupported_usdc_chain_counts.items())),
            "supported_candidate_chains": sorted({str(pair.chain_id) for pair in candidates}),
            "execution_quote_asset": "USDC",
            "pool_quote_asset_policy": "Any discovered pool quote; require executable USDC route and <=10% USD price reconciliation",
        }
        if not candidates:
            raise RuntimeError(
                "No discovered non-stable base pair has both GeckoTerminal and 1inch chain support"
            )
        # Probe a bounded set of the strongest discovery candidates. Each must pass
        # candle/route reconciliation before it can be selected. Provider errors,
        # including HTTP 429, propagate and stop selection; no stale fallback.
        candidates.sort(key=lambda p: (
            -float(p.liquidity_usd), -float(p.volume_24h_usd),
            str(p.chain_id), str(p.pair_address).lower(),
        ))
        # Multiple DexScreener pools can represent the same token route.
        # Keep one strongest pool per chain/base/quote token identity.
        unique_candidates = []
        seen_routes = set()
        for pair in candidates:
            route_key = (
                str(pair.chain_id).lower(),
                str(pair.base_address).lower(),
            )
            if route_key in seen_routes:
                continue
            seen_routes.add(route_key)
            unique_candidates.append(pair)
        candidates = unique_candidates
        discovery_diagnostics.update({
            "unique_base_token_count_across_chains": len({
                str(pair.base_address).lower() for pair in candidates
            }),
            "unique_chain_base_token_count": len(candidates),
            "duplicate_pools_collapsed": (
                int(discovery_diagnostics["supported_provider_candidates_any_quote"])
                - len(candidates)
            ),
        })
        shortlist = candidates[:MAX_EXECUTABLE_MARKET_CANDIDATES]
        quoted = []
        rejected = []
        quote_diagnostics = []
        for candidate in shortlist:
            try:
                quote = self.live_data.quote(
                    candidate, int(self.clock()), self.quote_notional_usd
                )
            except OneInchQuoteError as exc:
                # HTTP 400 and deterministic token-metadata incompatibilities
                # are candidate-level route rejections, not healthy quotes.
                # Try the next shortlisted asset; transient/provider failures
                # (429, 5xx, timeouts) still abort the preflight.
                message = str(exc)
                candidate_rejection = (
                    "HTTP 400" in message
                    or "USDC source decimals must be six" in message
                    or "1inch Token API HTTP 400" in message
                    or "no unrestricted, USD-pegged USDC token route" in message
                    or "does not verify this token as USD-pegged" in message
                    or "stable token symbol does not match" in message
                    or "stable token decimals are invalid" in message
                    or "stable token decimals are out of range" in message
                    or "marks the stable quote token as unavailable" in message
                    or "Fee-on-transfer stable quote tokens are unsupported" in message
                    # A crossed/inverted two-sided quote is unusable for this
                    # candidate. Reject it and continue discovery; never repair
                    # or reverse bid/ask values.
                    or "invalid two-sided market" in message
                )
                if not candidate_rejection:
                    raise
                rejected.append({
                    "pair_address": candidate.pair_address,
                    "symbol": f"{candidate.base_symbol}/{candidate.quote_symbol}",
                    "reason": f"No executable 1inch route: {exc}",
                })
                continue
            spread = float(quote.spread_pct)
            if not (spread >= 0.0 and spread < float("inf")):
                raise RuntimeError("Candidate returned an invalid executable spread")
            pool_price = float(getattr(candidate, "price_usd", quote.mid_price))
            pool_gap = abs(pool_price - quote.mid_price) / quote.mid_price
            eligible_bot_ids = [
                spec.bot_id for spec in BOT_CATALOG
                if spread <= float(spec.parameters["spread_ceiling_pct"])
            ]
            quote_row = {
                "chain_id": str(candidate.chain_id),
                "base_address": str(candidate.base_address).lower(),
                "pair_address": candidate.pair_address,
                "symbol": f"{candidate.base_symbol}/{candidate.quote_symbol}",
                "spread_pct": spread,
                "spread_eligible_bots": len(eligible_bot_ids),
                "spread_eligible_bot_ids": eligible_bot_ids,
                "liquidity_usd": float(candidate.liquidity_usd),
                "volume_24h_usd": float(candidate.volume_24h_usd),
                "pool_route_price_gap_pct": pool_gap * 100.0,
                "quote_status": "PASS" if pool_gap <= 0.10 else "REJECTED_PRICE_GAP",
            }
            quote_diagnostics.append(quote_row)
            if pool_gap > 0.10:
                rejected.append({
                    "pair_address": candidate.pair_address,
                    "symbol": f"{candidate.base_symbol}/{candidate.quote_symbol}",
                    "reason": f"DexScreener pool/route price gap {pool_gap:.4%} exceeds 10%",
                })
                continue
            quoted.append((len(eligible_bot_ids), spread, candidate))
        # Revalidate the entire bounded quote shortlist immediately before
        # choosing the candle-probe slots. A market that was wide during the
        # first discovery pass may have tightened; it must not be excluded
        # merely because its earlier quote ranked below the candle-probe cap.
        revalidated_quoted = []
        revalidation_diagnostics = []
        for _old_eligible, _old_spread, candidate in quoted:
            try:
                fresh_quote = self.live_data.quote(
                    candidate, int(self.clock()), self.quote_notional_usd
                )
            except OneInchQuoteError as exc:
                message = str(exc)
                candidate_rejection = any(marker in message for marker in (
                    "HTTP 400",
                    "no unrestricted, USD-pegged USDC token route",
                    "invalid two-sided market",
                    "does not verify this token as USD-pegged",
                    "stable token symbol does not match",
                    "stable token decimals are invalid",
                    "stable token decimals are out of range",
                    "marks the stable quote token as unavailable",
                    "Fee-on-transfer stable quote tokens are unsupported",
                ))
                if not candidate_rejection:
                    raise
                rejected.append({
                    "pair_address": candidate.pair_address,
                    "symbol": f"{candidate.base_symbol}/{candidate.quote_symbol}",
                    "reason": f"Fresh shortlist quote rejected: {exc}",
                })
                continue
            fresh_spread = float(fresh_quote.spread_pct)
            if not (fresh_spread >= 0.0 and fresh_spread < float("inf")):
                raise RuntimeError("Fresh shortlist quote returned an invalid executable spread")
            pool_price = float(getattr(candidate, "price_usd", fresh_quote.mid_price))
            pool_gap = abs(pool_price - fresh_quote.mid_price) / fresh_quote.mid_price
            if pool_gap > 0.10:
                rejected.append({
                    "pair_address": candidate.pair_address,
                    "symbol": f"{candidate.base_symbol}/{candidate.quote_symbol}",
                    "reason": f"Fresh DexScreener pool/route price gap {pool_gap:.4%} exceeds 10%",
                })
                continue
            fresh_eligible_ids = [
                spec.bot_id for spec in BOT_CATALOG
                if fresh_spread <= float(spec.parameters["spread_ceiling_pct"])
            ]
            revalidation_diagnostics.append({
                "chain_id": str(candidate.chain_id),
                "base_address": str(candidate.base_address).lower(),
                "pair_address": candidate.pair_address,
                "symbol": f"{candidate.base_symbol}/{candidate.quote_symbol}",
                "spread_pct": fresh_spread,
                "spread_eligible_bot_count": len(fresh_eligible_ids),
                "spread_eligible_bot_ids": fresh_eligible_ids,
                "observed_at_seconds": int(fresh_quote.observed_at_seconds),
                "pool_route_price_gap_pct": pool_gap * 100.0,
            })
            revalidated_quoted.append((len(fresh_eligible_ids), fresh_spread, candidate))
        quoted = revalidated_quoted
        # Prefer the candidate that admits the most bots under their unchanged
        # individual spread ceilings. Tie-break on lower fresh spread, then liquidity.
        # If none admit any bot, the tightest reconciled route remains diagnostic
        # only; the spread gate still blocks every bot and no trade is forced.
        quoted.sort(key=lambda row: (
            -row[0], row[1], -float(row[2].liquidity_usd),
            -float(row[2].volume_24h_usd),
            str(row[2].chain_id), str(row[2].pair_address).lower(),
        ))
        self.selected_pair = None
        self.selected_pairs = []
        accepted: list[tuple[int, float, Any]] = []
        fresh_quote_diagnostics = []
        candle_candidates_probed = 0
        for _discovery_eligible_count, _discovery_spread, candidate in quoted:
            if candle_candidates_probed >= self.max_candle_probe_candidates:
                break
            candle_candidates_probed += 1
            try:
                # Use the quote returned after candle retrieval for selection.
                # Discovery-time spreads are only a shortlist hint; they must
                # never determine the active-universe ranking.
                validated_bundle = self.live_data.fetch(
                    candidate, int(self.clock()), self.quote_notional_usd
                )
                fresh_spread = float(validated_bundle.quote.spread_pct)
                if not (fresh_spread >= 0.0 and fresh_spread < float("inf")):
                    raise RuntimeError("Candle-validated candidate returned an invalid executable spread")
                fresh_eligible_bot_ids = [
                    spec.bot_id for spec in BOT_CATALOG
                    if fresh_spread <= float(spec.parameters["spread_ceiling_pct"])
                ]
                fresh_quote_diagnostics.append({
                    "chain_id": str(candidate.chain_id),
                    "base_address": str(candidate.base_address).lower(),
                    "pair_address": candidate.pair_address,
                    "symbol": f"{candidate.base_symbol}/{candidate.quote_symbol}",
                    "fresh_spread_pct": fresh_spread,
                    "fresh_spread_eligible_bots": len(fresh_eligible_bot_ids),
                    "fresh_spread_eligible_bot_ids": fresh_eligible_bot_ids,
                    "quote_observed_at_seconds": int(validated_bundle.quote.observed_at_seconds),
                    "purpose": "Fresh post-candle quote used for active-universe ranking; final preflight re-quotes again",
                })
            except CandleQuoteMismatchError as exc:
                rejected.append({
                    "pair_address": candidate.pair_address,
                    "symbol": f"{candidate.base_symbol}/{candidate.quote_symbol}",
                    "reason": str(exc),
                })
                continue
            except ValueError as exc:
                message = str(exc)
                if "requires 201 completed candles for EMA200" not in message:
                    raise
                rejected.append({
                    "pair_address": candidate.pair_address,
                    "symbol": f"{candidate.base_symbol}/{candidate.quote_symbol}",
                    "reason": f"Insufficient completed 15m candle history: {message}",
                })
                continue
            except GeckoTerminalError as exc:
                # A 404 means this discovered pool has no OHLCV endpoint on
                # GeckoTerminal (e.g. stale/unindexed pool). Treat only that
                # deterministic candidate failure as a rejection; rate limits,
                # timeouts and provider outages must still abort the preflight.
                if "HTTP 404" not in str(exc):
                    raise
                rejected.append({
                    "pair_address": candidate.pair_address,
                    "symbol": f"{candidate.base_symbol}/{candidate.quote_symbol}",
                    "reason": f"GeckoTerminal pool candles unavailable: {exc}",
                })
                continue
            except OneInchQuoteError as exc:
                message = str(exc)
                candidate_rejection = any(marker in message for marker in (
                    "HTTP 400",
                    "no unrestricted, USD-pegged USDC token route",
                    "invalid two-sided market",
                    "does not verify this token as USD-pegged",
                    "stable token symbol does not match",
                    "stable token decimals are invalid",
                    "stable token decimals are out of range",
                    "marks the stable quote token as unavailable",
                    "Fee-on-transfer stable quote tokens are unsupported",
                ))
                if not candidate_rejection:
                    raise
                rejected.append({
                    "pair_address": candidate.pair_address,
                    "symbol": f"{candidate.base_symbol}/{candidate.quote_symbol}",
                    "reason": f"Fresh executable route rejected: {exc}",
                })
                continue
            accepted.append((len(fresh_eligible_bot_ids), fresh_spread, candidate))
        # Candle-validated fresh quotes, not discovery-time quotes, decide
        # which candidates occupy the bounded active market universe.
        accepted.sort(key=lambda row: (
            -row[0], row[1], -float(row[2].liquidity_usd),
            -float(row[2].volume_24h_usd),
            str(row[2].chain_id), str(row[2].pair_address).lower(),
        ))
        accepted = accepted[:self.max_active_markets]
        if accepted:
            self.selected_pairs = [row[2] for row in accepted]
            self.selected_pair = self.selected_pairs[0]
            selected_spread = accepted[0][1]
            selected_spread_eligible_bots = accepted[0][0]
        else:
            selected_spread = None
            selected_spread_eligible_bots = 0
        if self.selected_pair is None:
            self.market_selection_diagnostics = {
                "status": "NO_RECONCILED_CANDIDATE",
                "discovery_diagnostics": discovery_diagnostics,
                "candidate_probe_limit": MAX_EXECUTABLE_MARKET_CANDIDATES,
                "candle_probe_limit": self.max_candle_probe_candidates,
                "candle_candidates_probed": candle_candidates_probed,
                "candidates_probed": len(shortlist),
                "quoted_candidates": len(quoted),
                "max_spread_eligible_bots": max((row[0] for row in quoted), default=0),
                "selected_pair": None,
                "candidate_quotes": quote_diagnostics,
                "fresh_shortlist_revalidation": revalidation_diagnostics,
                "fresh_candle_validated_quotes": fresh_quote_diagnostics,
                "rejected_candidates": rejected,
            }
            rejection_summary = [
                f"{row.get('symbol')} ({row.get('pair_address')}): {row.get('reason')}"
                for row in rejected[:10]
            ]
            raise RuntimeError(
                "No shortlisted market passed candle/quote reconciliation; "
                "refusing to select a market. Rejections: "
                + (" | ".join(rejection_summary) if rejection_summary else "no candidate diagnostics")
            )
        self.market_selection_diagnostics = {
            "status": "PASS",
            "discovery_diagnostics": discovery_diagnostics,
            "candidate_probe_limit": MAX_EXECUTABLE_MARKET_CANDIDATES,
            "candle_probe_limit": MAX_CANDLE_PROBE_CANDIDATES,
            "candle_candidates_probed": candle_candidates_probed,
            "candidates_probed": len(shortlist),
            "quoted_candidates": len(quoted),
            "selected_pair": self.selected_pair.pair_address,
            "selected_symbol": f"{self.selected_pair.base_symbol}/{self.selected_pair.quote_symbol}",
            "active_market_universe": [
                {"pair_address": pair.pair_address,
                 "symbol": f"{pair.base_symbol}/{pair.quote_symbol}"}
                for pair in self.selected_pairs
            ],
            "active_market_count": len(self.selected_pairs),
            "active_market_limit": self.max_active_markets,
            "selected_spread_pct": selected_spread,
            "selected_spread_eligible_bots": selected_spread_eligible_bots,
            "candidate_quotes": quote_diagnostics,
            "fresh_shortlist_revalidation": revalidation_diagnostics,
            "fresh_candle_validated_quotes": fresh_quote_diagnostics,
            "rejected_candidates": rejected,
            "selection_rule": "revalidate every bounded candidate quote before candle-probe ranking, then rank candle-reconciled candidates by fresh post-candle executable quote while preserving unchanged spread ceilings; final entry eligibility is re-quoted again from the shared live snapshot",
        }
        self.market.set_tracked_pairs([
            TrackedPair(pair.chain_id, pair.pair_address)
            for pair in self.selected_pairs
        ])
        return self.selected_pair

    def _fetch_common_bundles(self):
        if not self.selected_pairs:
            self.discover_and_select()
        pairs = list(self.selected_pairs)
        observations = self.market.refresh()
        by_key = {(row.chain_id, row.pair_address): row for row in observations}
        if len(by_key) != len(pairs):
            raise RuntimeError("DexScreener did not refresh every active market exactly once")
        health = self.market.health(max_age_seconds=45)
        if not health["healthy"] or health["fresh_pairs"] != len(pairs):
            missing = health.get("missing_or_stale_pairs", [])
            raise RuntimeError(
                "One or more active DexScreener observations are stale or incomplete; "
                f"missing_or_stale_pairs={missing}"
            )
        bundles = []
        self.last_bundle_quote_rejections = []
        for pair in pairs:
            key = (pair.chain_id, pair.pair_address)
            matching = by_key.get(key)
            if matching is None:
                raise RuntimeError(f"Active market missing from fresh observations: {pair.pair_address}")
            try:
                bundle = self.live_data.fetch(pair, int(self.clock()), self.quote_notional_usd)
            except OneInchQuoteError as exc:
                message = str(exc)
                deterministic_rejection = any(marker in message for marker in (
                    "HTTP 400",
                    "no unrestricted, USD-pegged USDC token route",
                    "invalid two-sided market",
                    "does not verify this token as USD-pegged",
                    "stable token symbol does not match",
                    "stable token decimals are invalid",
                    "stable token decimals are out of range",
                    "marks the stable quote token as unavailable",
                    "Fee-on-transfer stable quote tokens are unsupported",
                ))
                if not deterministic_rejection:
                    raise
                self.last_bundle_quote_rejections.append({
                    "pair_address": pair.pair_address,
                    "symbol": f"{pair.base_symbol}/{pair.quote_symbol}",
                    "reason": str(exc),
                })
                continue
            dex_price = float(matching.price_usd)
            route_mid = float(bundle.quote.mid_price)
            relative_gap = abs(dex_price - route_mid) / route_mid
            if relative_gap > 0.10:
                raise RuntimeError(
                    f"DexScreener pool/1inch route divergence exceeds 10% for {pair.pair_address}"
                )
            bundles.append(bundle)
        if not bundles:
            details = " | ".join(
                f"{row['symbol']}: {row['reason']}"
                for row in self.last_bundle_quote_rejections
            )
            raise RuntimeError(
                "No active market has a valid executable quote; refusing preflight. "
                + details
            )
        observed_epoch = max(
            [self.clock(), *(bundle.quote.observed_at_seconds for bundle in bundles)]
        )
        observed_at = datetime.fromtimestamp(
            observed_epoch, tz=timezone.utc
        ).isoformat()
        return bundles, observed_at

    def _fetch_common_bundle(self):
        bundles, observed_at = self._fetch_common_bundles()
        # Retain the single-bundle interface for read-only preflight displays.
        return bundles[0], observed_at

    def network_fees_for_bundles(self, bundles: list[Any], now_seconds: int) -> dict[str, dict[str, float]]:
        fee_builder = getattr(self.live_data, "network_fees_for_bundles", None)
        if not callable(fee_builder):
            raise RuntimeError("Validated network-fee provider is unavailable")
        return fee_builder(bundles, now_seconds)

    def preflight(self) -> LivePreflightReport:
        """Evaluate every bot independently across the complete active market universe."""
        bundles, observed_at = self._fetch_common_bundles()
        if not bundles:
            raise RuntimeError("Preflight requires at least one reconciled active market")
        # A route can widen between post-candle selection and the final entry
        # snapshot. If every selected route now fails every bot's unchanged
        # spread ceiling, perform one fresh full-universe reselection before
        # declaring the entry gate blocked. This is a retry, never a gate bypass.
        max_spread_ceiling = max(
            float(spec.parameters["spread_ceiling_pct"]) for spec in BOT_CATALOG
        )
        if not any(
            float(bundle.snapshot.spread_pct) <= max_spread_ceiling
            for bundle in bundles
        ):
            refresh_interval = int(
                getattr(self.live_data, "candle_refresh_seconds", 900)
            )
            last_retry = self._last_final_quote_reselection_seconds
            retry_due = (
                last_retry is None
                or int(self.clock()) - last_retry >= refresh_interval
            )
            if retry_due:
                self.selected_pairs = []
                self.selected_pair = None
                self.discover_and_select()
                self._last_final_quote_reselection_seconds = int(self.clock())
                self.market_selection_diagnostics["final_quote_reselection_attempts"] = 1
                bundles, observed_at = self._fetch_common_bundles()
            else:
                # Reuse the already validated market set during the candle-cache
                # window. Fresh executable quotes are still obtained above.
                self.market_selection_diagnostics["final_quote_reselection_attempts"] = 0
                self.market_selection_diagnostics[
                    "final_quote_reselection_skipped_due_to_cooldown"
                ] = True
        else:
            self.market_selection_diagnostics["final_quote_reselection_attempts"] = 0
            self.market_selection_diagnostics[
                "final_quote_reselection_skipped_due_to_cooldown"
            ] = False
        decisions_list: list[StrategyPreflight] = []
        # Preflight mirrors execution: one independent strategy decision for
        # every bot/market pair, not one selected coin per bot.
        for spec in BOT_CATALOG:
            for candidate_bundle in bundles:
                signal = evaluate_entry(spec, candidate_bundle.snapshot)
                diagnostic_snapshot = replace(candidate_bundle.snapshot, spread_pct=0.0)
                raw_signal = evaluate_entry(spec, diagnostic_snapshot)
                decision_reason = (
                    signal.reason if signal.action == "BUY"
                    else (
                        "Spread ceiling exceeded; entry blocked"
                        if raw_signal.action == "BUY"
                        else raw_signal.reason
                    )
                )
                decisions_list.append(StrategyPreflight(
                    bot_id=spec.bot_id,
                    bot_name=spec.name,
                    family=spec.family,
                    variant=spec.variant,
                    entry_rule=spec.entry_rule,
                    parameters=dict(spec.parameters),
                    risk_per_trade_pct=float(spec.risk_per_trade_pct),
                    max_position_pct=float(spec.max_position_pct),
                    spread_ceiling_pct=float(spec.parameters["spread_ceiling_pct"]),
                    spread_pct=float(candidate_bundle.snapshot.spread_pct),
                    spread_passed=(
                        float(candidate_bundle.snapshot.spread_pct)
                        <= float(spec.parameters["spread_ceiling_pct"])
                    ),
                    action=(signal.action if signal.action == "BUY" else "HOLD"),
                    reason=decision_reason,
                    reference_price=float(candidate_bundle.snapshot.close),
                    raw_action_before_spread_filter=(
                        raw_signal.action if raw_signal.action == "BUY" else "HOLD"
                    ),
                    raw_reason_before_spread_filter=raw_signal.reason,
                    selected_market_symbol=candidate_bundle.symbol,
                ))
        decisions = tuple(decisions_list)
        # Preserve legacy top-level quote/snapshot fields as the primary market;
        # each bot decision now records the market selected from the full universe.
        bundle = bundles[0]
        buys = sum(row.action == "BUY" for row in decisions)
        report = LivePreflightReport(
            observed_at_utc=observed_at,
            symbol=bundle.symbol,
            chain_id=bundle.quote.chain_id,
            dex_pair_address=bundle.dex_pair_address,
            quote_market_id=bundle.quote_market_id,
            quote_provider=bundle.quote.provider,
            quote_notional_usd=bundle.quote.notional_usd,
            quote_bid=bundle.quote.bid_price,
            quote_ask=bundle.quote.ask_price,
            quote_spread_pct=bundle.quote.spread_pct,
            candle_token=bundle.candle_token,
            candle_count_15m=len(bundle.candles_15m),
            candle_count_1h=len(bundle.candles_1h),
            candle_count_4h=len(bundle.candles_4h),
            bots_evaluated=len({row.bot_id for row in decisions}),
            buy_signals=buys,
            hold_signals=len(decisions) - buys,
            spread_eligible_bots=len({row.bot_id for row in decisions if row.spread_passed}),
            raw_buy_signals_before_spread=sum(
                row.raw_action_before_spread_filter == "BUY" for row in decisions
            ),
            spread_blocked_raw_buy_signals=sum(
                row.raw_action_before_spread_filter == "BUY" and not row.spread_passed
                for row in decisions
            ),
            paper_trades_created=0,
            exchange_orders_sent=0,
            snapshot_diagnostics={
                name: float(getattr(bundle.snapshot, name))
                for name in (
                    "close", "ema_fast", "ema_slow", "ema_long", "rsi",
                    "volume_ratio", "adx", "atr_pct", "macd_hist",
                    "breakout_pct", "vwap_gap_pct", "momentum_15m",
                    "momentum_1h", "momentum_4h", "bb_percent_b",
                    "range_position", "trend_strength", "spread_pct",
                )
            },
            decisions=decisions,
        )
        self.last_preflight_report = report
        return report

    def paper_tick(self) -> dict[str, Any]:
        """Process exactly one paper tick; never sends exchange orders."""
        if not (self.official_bracket_confirmed or self.r1g_ranking_run_confirmed):
            raise RuntimeError(
                "Paper round blocked: R1g seed order is not verified for knockout; explicitly authorize a new R1g ranking run instead"
            )
        if not self.paper_enabled:
            raise RuntimeError("Paper tick blocked: paper_enabled must be explicitly true")
        if self.session is None:
            raise RuntimeError("Paper tick requires an initialized 50-account round session")
        bundles, observed_at = self._fetch_common_bundles()
        fee_builder = getattr(self.live_data, "network_fees_for_bundles", None)
        if not callable(fee_builder):
            raise RuntimeError("Paper tick blocked: validated network-fee provider is unavailable")
        observed_seconds = int(datetime.fromisoformat(
            observed_at.replace("Z", "+00:00")
        ).timestamp())
        network_fees = fee_builder(bundles, observed_seconds)
        if set(network_fees) != {bundle.symbol for bundle in bundles}:
            raise RuntimeError("Paper tick blocked: network-fee estimates do not cover every active market")
        results = self.session.process_tick(
            observed_at, bundles, network_fees_by_symbol=network_fees,
        )
        if self.checkpoint_path:
            save_checkpoint(self.session, self.checkpoint_path)
        return {
            "round_id": self.session.round_id,
            "observed_at_utc": observed_at,
            "symbol": self.selected_pair and f"{self.selected_pair.base_symbol}/{self.selected_pair.quote_symbol}",
            "markets_processed": [bundle.symbol for bundle in bundles],
            "market_count": len(bundles),
            "bots_processed": len({row.bot_id for row in results}),
            "paper_trades_created": sum(row.trade_id is not None for row in results),
            "exchange_orders_sent": 0,
            "quote_notional_usd_per_market": [bundle.quote.notional_usd for bundle in bundles],
            "actions": [asdict(row) for row in results],
        }

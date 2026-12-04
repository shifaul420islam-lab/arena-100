"""Per-observation ARENA 50 paper position manager.

Consumes caller-supplied snapshots. When an executable quote is supplied,
entries use ask and exits use bid. No exchange orders are ever sent.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime
import math
from typing import Any

from arena100.quote_validation import ExecutableQuote
from arena100.strategies import evaluate_entry, should_exit
from .catalog import BOT_CATALOG
from .paper import PaperAccount
from .signals import size_entry


def _market_strength(spec: Any, market: Any) -> float:
    """Bot-specific strength score used only to rank markets that already pass BUY.

    Every bot uses its own family/parameters. This never turns a HOLD into a BUY.
    """
    p = spec.parameters
    f = spec.family
    close = max(float(market.close), 1e-12)
    if f == "trend":
        margins = [
            (market.ema_fast - market.ema_slow) / close * 100.0,
            (market.close - market.ema_long) / close * 100.0,
            market.adx - p["min_adx"],
        ]
    elif f == "momentum":
        margins = [
            market.momentum_15m - p["min_m15"],
            market.macd_hist - p["min_macd"],
            p["max_rsi"] - market.rsi,
        ]
    elif f == "breakout":
        margins = [
            market.breakout_pct - p["breakout_threshold"],
            market.volume_ratio - p["min_volume"],
        ]
    elif f == "mean_reversion":
        margins = [
            p["entry_rsi"] - market.rsi,
            p["entry_bollinger_b"] - market.bb_percent_b,
            p["max_trend"] - market.trend_strength,
        ]
    elif f == "volume":
        margins = [
            market.volume_ratio - p["min_volume"],
            market.momentum_15m - p["min_m15"],
            (market.close - market.ema_fast) / close * 100.0,
        ]
    elif f == "volatility":
        margins = [
            market.atr_pct - p["min_atr_pct"],
            p["max_atr_pct"] - market.atr_pct,
            market.breakout_pct - p["min_breakout"],
        ]
    elif f == "multi_timeframe":
        margins = [
            market.momentum_4h - p["min_m4h"],
            market.momentum_1h - p["min_m1h"],
            market.momentum_15m - p["min_m15"],
        ]
    elif f == "regime_adaptive":
        if market.trend_strength >= p["trend_gate"]:
            margins = [
                (market.ema_fast - market.ema_slow) / close * 100.0,
                market.momentum_1h,
                market.trend_strength - p["trend_gate"],
            ]
        else:
            margins = [
                p["entry_rsi"] - market.rsi,
                p["entry_bollinger_b"] - market.bb_percent_b,
                p["trend_gate"] - market.trend_strength,
            ]
    elif f == "price_action":
        margins = [
            market.range_position - p["min_range_position"],
            (market.close - market.ema_fast) / close * 100.0,
            market.vwap_gap_pct - p["min_vwap_gap"],
        ]
    else:
        # Hybrid bots use their own threshold; other feature margins break ties.
        from arena100.strategies import _hybrid_score
        margins = [
            _hybrid_score(market) - p["score_threshold"],
            market.momentum_15m,
            market.volume_ratio - 1.0,
        ]
    # The weakest required condition determines robustness; use the mean as a
    # small tie-break contribution. All values are strategy-specific margins.
    return min(margins) + 0.1 * (sum(margins) / len(margins))


@dataclass(frozen=True)
class BotTickResult:
    bot_id: str
    symbol: str
    action: str
    reason: str
    trade_id: int | None = None


class Arena50PaperManager:
    def __init__(self, accounts: dict[str, PaperAccount]):
        expected = {b.bot_id for b in BOT_CATALOG}
        if set(accounts) != expected:
            raise ValueError("Manager requires exactly one account for every ARENA 50 bot")
        self.accounts = accounts

    def process_snapshot(
        self, symbol: str, market: Any, timestamp: str,
        network_fee_usd: float = 0.0, *,
        network_fee_buy_usd: float | None = None,
        network_fee_sell_usd: float | None = None,
        quote: ExecutableQuote | None = None,
        market_id: str | None = None,
        bot_ids: set[str] | None = None,
    ) -> list[BotTickResult]:
        if not symbol:
            raise ValueError("symbol is required")
        now = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
        buy_network_fee = network_fee_usd if network_fee_buy_usd is None else network_fee_buy_usd
        sell_network_fee = network_fee_usd if network_fee_sell_usd is None else network_fee_sell_usd
        bid_price = ask_price = market.close
        exit_market = market
        if quote is not None:
            if not market_id or quote.market_id != market_id:
                raise ValueError("Executable quote market_id must match the requested market")
            quote.require_fresh(int(now.timestamp()))
            if market.spread_pct is None or not math.isclose(
                quote.spread_pct, market.spread_pct, rel_tol=1e-6, abs_tol=1e-6
            ):
                raise ValueError("Quote spread does not match the strategy snapshot")
            bid_price, ask_price = quote.bid_price, quote.ask_price
            # Exit decisions and mark-to-market use the executable sell side.
            exit_market = replace(market, close=bid_price)

        results: list[BotTickResult] = []
        selected_ids = {b.bot_id for b in BOT_CATALOG} if bot_ids is None else set(bot_ids)
        known_ids = {b.bot_id for b in BOT_CATALOG}
        if not selected_ids or not selected_ids.issubset(known_ids):
            raise ValueError("bot_ids must contain known ARENA 50 bot IDs")
        for spec in BOT_CATALOG:
            if spec.bot_id not in selected_ids:
                continue
            account = self.accounts[spec.bot_id]
            if symbol in account.positions:
                pos = account.positions[symbol]
                opened = datetime.fromisoformat(pos.opened_at.replace("Z", "+00:00"))
                held_minutes = max(0, int((now - opened).total_seconds() / 60))
                pnl_pct = (bid_price / pos.entry_price - 1.0) * 100.0
                stop_pct = ((pos.entry_price - pos.stop_price) / pos.entry_price * 100.0
                            if pos.stop_price is not None else None)
                target_pct = ((pos.target_price - pos.entry_price) / pos.entry_price * 100.0
                              if pos.target_price is not None else None)
                account.mark({symbol: bid_price}, timestamp)
                exit_now, reason = should_exit(
                    spec, exit_market, pnl_pct, held_minutes,
                    stop_distance_pct=stop_pct,
                    target_distance_pct=target_pct,
                )
                if exit_now:
                    trade = account.sell(symbol, bid_price, timestamp,
                                          network_fee_usd=sell_network_fee,
                                          reason=reason)
                    results.append(BotTickResult(spec.bot_id, symbol, "SELL",
                                                 reason, trade.trade_id))
                else:
                    results.append(BotTickResult(spec.bot_id, symbol, "HOLD",
                                                 "POSITION_OPEN", None))
                continue

            signal = evaluate_entry(spec, market)
            if signal.action != "BUY":
                results.append(BotTickResult(spec.bot_id, symbol, "HOLD",
                                             signal.reason, None))
                continue
            gross, _ = size_entry(spec, signal, account.cash, account.cash,
                                  ask_price, account.buy_fee_rate)
            if gross <= 0:
                results.append(BotTickResult(spec.bot_id, symbol, "HOLD",
                                             "RISK_SIZE_ZERO", None))
                continue
            stop_price = ask_price * (1 - signal.stop_distance_pct / 100)
            target_price = ask_price * (1 + signal.target_distance_pct / 100)
            trade = account.buy(
                symbol, ask_price, gross, timestamp,
                network_fee_usd=buy_network_fee,
                reason=signal.reason, stop_price=stop_price,
                target_price=target_price,
            )
            results.append(BotTickResult(spec.bot_id, symbol, "BUY",
                                         signal.reason, trade.trade_id))
        return results

    def process_market_universe(
        self, bundles: list[Any], timestamp: str,
        network_fees_by_symbol: dict[str, Any] | None = None,
    ) -> list[BotTickResult]:
        """Give every bot an independent choice across the supplied live markets.

        Existing positions are managed only against their own market. Bots with
        no open position evaluate every candidate and enter at most one market.
        Candidate order is deterministic; the first qualifying BUY is selected.
        """
        if not bundles:
            raise ValueError("At least one live market bundle is required")
        by_symbol = {item.symbol: item for item in bundles}
        if len(by_symbol) != len(bundles):
            raise ValueError("Market universe contains duplicate symbols")
        fees = network_fees_by_symbol or {}
        results: list[BotTickResult] = []
        # Every bot evaluates every validated market independently on every tick.
        # A bot may enter several different coins; multiple bots may enter the
        # same coin. Cash/risk sizing, not a one-coin rule, limits each wallet.
        for item in bundles:
            fee_entry = fees.get(item.symbol, 0.0)
            if isinstance(fee_entry, dict):
                if "buy" not in fee_entry or "sell" not in fee_entry:
                    raise ValueError(f"Both BUY and SELL network fees are required for {item.symbol}")
                results.extend(self.process_snapshot(
                    item.symbol, item.snapshot, timestamp,
                    network_fee_buy_usd=fee_entry["buy"],
                    network_fee_sell_usd=fee_entry["sell"],
                    quote=item.quote, market_id=item.quote_market_id,
                ))
            else:
                # Retain the scalar form for deterministic legacy unit fixtures.
                results.extend(self.process_snapshot(
                    item.symbol, item.snapshot, timestamp,
                    network_fee_usd=fee_entry,
                    quote=item.quote, market_id=item.quote_market_id,
                ))
        expected_decisions = len(BOT_CATALOG) * len(bundles)
        if len(results) != expected_decisions:
            raise RuntimeError(
                f"Market-universe processing evaluated {len(results)} bot/market pairs; "
                f"expected {expected_decisions}"
            )
        identities = {(row.bot_id, row.symbol) for row in results}
        if len(identities) != expected_decisions:
            raise RuntimeError("A bot/market pair received more than one decision in this tick")
        return results

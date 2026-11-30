"""Manual, read-only live-data paper simulation for all 100 ARENA bots.

This is an isolated PAPER-DRY-RUN. It never places orders, writes tournament
state, assigns seeds, or starts official R1g.
"""
from __future__ import annotations

import argparse
import json
import math
import time
from typing import Callable

from arena100.binance_market_data import BinanceSpotClient
from arena100.binance_paper_feed import build_binance_market_tick
from arena100.config import TournamentConfig
from arena100.round_engine import MarketTick, simulate_r1g


def run_live_paper_round(
    client: BinanceSpotClient,
    symbol: str = "BTCUSDT",
    duration_seconds: int = 3600,
    observation_seconds: int = 20,
    *,
    config: TournamentConfig | None = None,
    clock: Callable[[], float] = time.time,
    monotonic: Callable[[], float] = time.monotonic,
    sleeper: Callable[[float], None] = time.sleep,
    tick_builder: Callable[..., MarketTick] = build_binance_market_tick,
) -> dict:
    """Collect one symbol's live observations, then simulate all 100 bots.

    A failed/missed market-data observation aborts the run; partial results are
    never presented as a completed paper round. Top-of-book size is checked
    against $400, the maximum 40% allocation from each $1,000 bot bankroll.
    """
    if not isinstance(symbol, str) or not symbol.strip() or not symbol.strip().isalnum():
        raise ValueError("A valid Binance Spot symbol is required")
    if isinstance(duration_seconds, bool) or not isinstance(duration_seconds, int):
        raise ValueError("Duration must be an integer number of seconds")
    if not 60 <= duration_seconds <= 3600:
        raise ValueError("Duration must be between 60 seconds and 3600 seconds")
    if isinstance(observation_seconds, bool) or not isinstance(observation_seconds, int):
        raise ValueError("Observation cadence must be an integer number of seconds")
    if not 5 <= observation_seconds <= 60:
        raise ValueError("Observation cadence must be between 5 and 60 seconds")

    started = monotonic()
    deadline = started + duration_seconds
    next_scan = started
    ticks: list[MarketTick] = []
    normalized_symbol = symbol.upper().strip()

    while True:
        wait = next_scan - monotonic()
        if wait > 0:
            sleeper(wait)

        tick = tick_builder(
            client,
            normalized_symbol,
            int(clock()),
            requested_notional_usd=400.0,
            max_quote_age_seconds=10,
        )
        if tick.market_id != f"binance:spot:{normalized_symbol}":
            raise ValueError("Paper feed returned an unexpected market identity")
        if ticks and tick.timestamp_seconds <= ticks[-1].timestamp_seconds:
            raise ValueError("Live observations must have strictly increasing quote timestamps")
        ticks.append(tick)

        elapsed = monotonic() - started
        if elapsed >= duration_seconds:
            break
        if elapsed > duration_seconds + observation_seconds:
            raise RuntimeError("Observation schedule overran; paper round aborted")

        elapsed_slots = math.floor(elapsed / observation_seconds) + 1
        next_scan = min(started + elapsed_slots * observation_seconds, deadline)

    observed_seconds = ticks[-1].timestamp_seconds - ticks[0].timestamp_seconds
    if len(ticks) < 2 or observed_seconds < duration_seconds - observation_seconds:
        raise RuntimeError("Insufficient live observation coverage; paper round aborted")

    results = simulate_r1g(
        ticks,
        config=config,
        network_fee_per_trade=0.0,
        round_id="PAPER-DRY-RUN",
    )
    bot_rows = [
        {
            "bot_id": row.bot_id,
            "pnl_usd": round(row.pnl, 8),
            "ending_equity_usd": round(row.ending_equity, 8),
            "trade_count": len(row.trades),
            "cumulative_buys_usd": round(row.cumulative_buys, 8),
            "dollar_minutes": round(row.dollar_minutes, 8),
            "qualified_under_r1g_floor": row.qualified,
        }
        for row in results
    ]
    return {
        "status": "PASS",
        "mode": "PAPER-DRY-RUN",
        "symbol": normalized_symbol,
        "market_id": ticks[0].market_id,
        "requested_duration_seconds": duration_seconds,
        "observed_duration_seconds": observed_seconds,
        "observation_count": len(ticks),
        "observation_cadence_seconds": observation_seconds,
        "bot_count": len(results),
        "profitable_bot_count": sum(row.pnl > 0 for row in results),
        "qualified_bot_count": sum(row.qualified for row in results),
        "total_simulated_trades": sum(len(row.trades) for row in results),
        "trading": False,
        "official_r1g_started": False,
        "results": bot_rows,
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run an isolated live-data paper simulation for all 100 ARENA bots."
    )
    parser.add_argument("--symbol", default="BTCUSDT")
    parser.add_argument("--duration-minutes", type=int, choices=(1, 5, 60), default=60)
    parser.add_argument("--observation-seconds", type=int, default=20)
    args = parser.parse_args()

    report = run_live_paper_round(
        BinanceSpotClient(),
        symbol=args.symbol,
        duration_seconds=args.duration_minutes * 60,
        observation_seconds=args.observation_seconds,
    )
    print(json.dumps(report, sort_keys=True), flush=True)


if __name__ == "__main__":
    main()

"""Recoverable 60-minute live-data orchestration for ARENA 50.

This layer schedules real observations; it never fabricates ticks or catches up
with synthetic data. Provider and timing failures stop the round with the last
valid checkpoint preserved.
"""
from __future__ import annotations

import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from .reporting import export_round_bundle


class Arena50LiveRoundOrchestrator:
    def __init__(
        self,
        driver: Any,
        session: Any,
        output_dir: str | Path,
        *,
        monotonic: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        wall_clock: Callable[[], float] = time.time,
    ):
        if driver.session is not session:
            raise ValueError("Driver and orchestrator must use the same round session")
        ranking_authorized = bool(getattr(driver, "r1g_ranking_run_confirmed", False))
        bracket_authorized = bool(driver.official_bracket_confirmed)
        if not (ranking_authorized or bracket_authorized) or not driver.paper_enabled:
            raise RuntimeError("Live round blocked until R1g ranking or verified knockout bracket and paper execution are explicitly enabled")
        if session.settled:
            raise ValueError("Cannot orchestrate an already settled round")
        self.driver = driver
        self.session = session
        self.output_dir = Path(output_dir)
        self.monotonic = monotonic
        self.sleep = sleep
        self.wall_clock = wall_clock

    def _wait_until(self, deadline: float) -> None:
        remaining = deadline - self.monotonic()
        if remaining > 0:
            self.sleep(remaining)
        if self.monotonic() > deadline + self.session.config.observation_seconds:
            raise RuntimeError("Scheduler missed the live observation deadline; round stopped")

    def run(self) -> dict[str, Any]:
        """Run scheduled 20-second observations, settle, and export the audit bundle."""
        interval = self.session.config.observation_seconds
        started_epoch = self.session.started.timestamp()
        ends_epoch = self.session.ends.timestamp()
        now_epoch = self.wall_clock()
        if now_epoch < started_epoch:
            raise RuntimeError("Local clock is before the official round start")
        if now_epoch >= ends_epoch and (
            self.session.last_tick is None or self.session.tick_count < 1
        ):
            raise RuntimeError(
                "Round window elapsed without a valid checkpoint; refusing an unobserved round"
            )

        mono_now = self.monotonic()
        # A restored checkpoint resumes with the next observation due 20 seconds
        # after the last accepted tick. It does not fabricate missed observations.
        if self.session.last_tick is None:
            next_deadline = mono_now
        else:
            last_epoch = self.session.last_tick.timestamp()
            due_in = max(0.0, last_epoch + interval - now_epoch)
            next_deadline = mono_now + due_in

        # A verified checkpoint may resume after the round boundary and
        # proceed directly to final settlement. Missed ticks are never replayed.
        while self.wall_clock() < ends_epoch:
            current_epoch = self.wall_clock()
            self._wait_until(next_deadline)
            if self.wall_clock() >= ends_epoch:
                break
            # Provider work is performed only after the scheduler deadline.
            self.driver.paper_tick()
            # The next deadline is anchored to the previous scheduled deadline,
            # not the end of network work, preventing cumulative drift.
            next_deadline += interval
            if self.monotonic() - next_deadline > interval * 2:
                raise RuntimeError("Live provider processing fell more than 40 seconds behind schedule")

        # Do not settle early. The final fresh executable quote is fetched after
        # the 60-minute boundary; settle() validates freshness and open symbols.
        remaining = ends_epoch - self.wall_clock()
        if remaining > 0:
            self.sleep(remaining)
        if self.wall_clock() < ends_epoch:
            raise RuntimeError("Scheduler could not reach the official round end")
        if hasattr(self.driver, "_fetch_common_bundles"):
            bundles, observed_at = self.driver._fetch_common_bundles()
        else:
            # Backward-compatible adapter for deterministic orchestration tests.
            bundle, observed_at = self.driver._fetch_common_bundle()
            bundles = [bundle]
        observed = datetime.fromisoformat(observed_at.replace("Z", "+00:00"))
        if observed.timestamp() < ends_epoch:
            raise RuntimeError("Final market observation predates the scheduled round end")
        fee_builder = getattr(self.driver, "network_fees_for_bundles", None)
        if callable(fee_builder):
            network_fees = fee_builder(bundles, int(observed.timestamp()))
            settlement = self.session.settle(
                observed_at, bundles, network_fees_by_symbol=network_fees,
            )
        else:
            # Deterministic orchestration fixtures predate the live fee provider.
            settlement = self.session.settle(observed_at, bundles)
        files = export_round_bundle(self.session, settlement, self.output_dir)
        return {
            "round_id": self.session.round_id,
            "started_at_utc": settlement.started_at,
            "settled_at_utc": settlement.settled_at,
            "tick_count": self.session.tick_count,
            "bot_count": len(settlement.bot_results),
            "qualified_bots": sum(row.qualified for row in settlement.bot_results),
            "paper_trades": sum(len(account.trades) for account in self.session.accounts.values()),
            "exchange_orders_sent": 0,
            "report_files": files,
        }

#!/usr/bin/env python3
"""Run a new, live-data-backed 60-minute R1g paper ranking round."""
from __future__ import annotations

import argparse
import json
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

from arena50.catalog import BOT_CATALOG
from arena50.checkpoint import save_checkpoint
from arena50.config import Arena50Config
from arena50.live_data import Arena50CachedLiveMarketData, Arena50LiveMarketData
from arena50.live_round import Arena50LiveRoundDriver
from arena50.market import Arena50Market
from arena50.orchestrator import Arena50LiveRoundOrchestrator
from arena50.paper import new_round_accounts
from arena50.round_runner import Arena50RoundSession


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", default="data/arena50/r1g-output")
    parser.add_argument("--checkpoint", default="data/arena50/r1g-checkpoint.json")
    args = parser.parse_args()

    if not __import__("os").environ.get("ONEINCH_API_KEY", "").strip():
        raise SystemExit("R1g blocked: ONEINCH_API_KEY is not configured")

    config = Arena50Config()
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    checkpoint = Path(args.checkpoint)
    if checkpoint.exists():
        raise SystemExit(
            f"R1g blocked: existing checkpoint found at {checkpoint}; "
            "do not overwrite an unfinished run. Archive it before a fresh start."
        )

    market = Arena50Market(interval_seconds=config.observation_seconds)
    live_data = Arena50CachedLiveMarketData(Arena50LiveMarketData())

    # Validate live discovery, candles, executable quote routing and unchanged
    # bot spread limits before the official 60-minute clock begins.
    preflight_driver = Arena50LiveRoundDriver(
        market,
        live_data,
        r1g_ranking_run_confirmed=True,
        paper_enabled=True,
        max_active_markets=8,
        max_candle_probe_candidates=8,
    )
    preflight = preflight_driver.preflight()
    preflight_path = output_dir / "R1g-preflight.json"
    preflight_artifact = asdict(preflight)
    # Preserve the full discovery-time quote ranking and candidate rejections
    # beside the fresh entry snapshot. This makes a blocked preflight actionable
    # without weakening spread ceilings or guessing why candidates were skipped.
    preflight_artifact["market_selection_diagnostics"] = (
        preflight_driver.market_selection_diagnostics
    )
    preflight_artifact["discovery_diagnostics"] = market.discovery_diagnostics
    preflight_path.write_text(
        json.dumps(preflight_artifact, indent=2, sort_keys=True, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    if preflight.spread_eligible_bots < 1:
        raise SystemExit(
            "R1g not started: no bot passes the current executable-spread gate. "
            f"Preflight report: {preflight_path}"
        )

    started = datetime.now(timezone.utc).isoformat()
    accounts = new_round_accounts(
        [spec.bot_id for spec in BOT_CATALOG], "R1g", config
    )
    session = Arena50RoundSession("R1g", started, accounts, config)
    preflight_driver.attach_r1g_session(session, str(checkpoint))

    # Save a valid first checkpoint only after the first real tick. The
    # orchestrator enforces 20-second observations and the complete 60 minutes.
    orchestrator = Arena50LiveRoundOrchestrator(
        preflight_driver, session, output_dir
    )
    result = orchestrator.run()
    if result.get("round_id") != "R1g" or result.get("bot_count") != 50:
        raise RuntimeError("R1g settlement report failed the 50-bot identity check")
    if result.get("tick_count", 0) < 2:
        raise RuntimeError("R1g settlement has insufficient live observations")
    checkpoint.unlink(missing_ok=True)
    print(json.dumps({
        "status": "COMPLETED",
        "round_id": "R1g",
        "ranking_artifact": result["report_files"].get("r1g_seeds"),
        **result,
    }, indent=2, sort_keys=True), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

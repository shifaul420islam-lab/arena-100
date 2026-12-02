import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

from arena50.config import Arena50Config
from arena50.orchestrator import Arena50LiveRoundOrchestrator


START = datetime(2026, 12, 2, 0, 0, tzinfo=timezone.utc).timestamp()


class FakeTime:
    def __init__(self):
        self.epoch = START
        self.mono = 1000.0
    def wall(self):
        return self.epoch
    def monotonic(self):
        return self.mono
    def sleep(self, seconds):
        self.epoch += seconds
        self.mono += seconds


class FakeSession:
    def __init__(self):
        self.config = Arena50Config()
        self.started = datetime.fromtimestamp(START, timezone.utc)
        self.ends = datetime.fromtimestamp(START + 3600, timezone.utc)
        self.last_tick = None
        self.tick_count = 0
        self.settled = False
        self.round_id = "R2a"
        self.accounts = {str(i): SimpleNamespace(trades=[]) for i in range(50)}
    def settle(self, timestamp, bundles):
        self.settled = True
        self.settlement_timestamp = timestamp
        return SimpleNamespace(
            round_id=self.round_id, started_at=self.started.isoformat(),
            settled_at=timestamp, bot_results=[SimpleNamespace(qualified=False) for _ in range(50)],
        )


class FakeDriver:
    def __init__(self, session, clock):
        self.session = session
        self.official_bracket_confirmed = True
        self.paper_enabled = True
        self.clock = clock
        self.fail = False
        self.processing_delay = 0.0
        self.final_quote_age_seconds = 0.0
    def paper_tick(self):
        if self.fail:
            raise RuntimeError("provider unavailable")
        if self.processing_delay:
            self.clock.sleep(self.processing_delay)
        stamp = datetime.fromtimestamp(self.clock.wall(), timezone.utc)
        self.session.last_tick = stamp
        self.session.tick_count += 1
    def _fetch_common_bundle(self):
        stamp = datetime.fromtimestamp(self.clock.wall() - self.final_quote_age_seconds, timezone.utc).isoformat()
        return SimpleNamespace(), stamp


class Arena50OrchestratorTests(unittest.TestCase):
    def test_runs_180_live_tick_slots_then_settles_and_exports(self):
        clock = FakeTime()
        session = FakeSession()
        driver = FakeDriver(session, clock)
        with patch("arena50.orchestrator.export_round_bundle", return_value={"report": "R2a.json"}):
            result = Arena50LiveRoundOrchestrator(
                driver, session, "/tmp/arena50-test",
                monotonic=clock.monotonic, sleep=clock.sleep, wall_clock=clock.wall,
            ).run()
        self.assertEqual(result["tick_count"], 180)
        self.assertEqual(result["bot_count"], 50)
        self.assertEqual(result["exchange_orders_sent"], 0)
        self.assertTrue(session.settled)
        self.assertEqual(result["report_files"], {"report": "R2a.json"})

    def test_provider_failure_stops_without_settlement_or_fake_catchup(self):
        clock = FakeTime()
        session = FakeSession()
        driver = FakeDriver(session, clock)
        driver.fail = True
        with self.assertRaisesRegex(RuntimeError, "provider unavailable"):
            Arena50LiveRoundOrchestrator(
                driver, session, "/tmp/arena50-test",
                monotonic=clock.monotonic, sleep=clock.sleep, wall_clock=clock.wall,
            ).run()
        self.assertEqual(session.tick_count, 0)
        self.assertFalse(session.settled)


    def test_checkpoint_recovery_after_round_end_skips_ticks_and_settles(self):
        clock = FakeTime()
        clock.epoch = START + 3605
        session = FakeSession()
        session.last_tick = datetime.fromtimestamp(START + 3580, timezone.utc)
        session.tick_count = 179
        driver = FakeDriver(session, clock)
        with patch("arena50.orchestrator.export_round_bundle", return_value={"report": "R2a.json"}):
            result = Arena50LiveRoundOrchestrator(
                driver, session, "/tmp/arena50-test",
                monotonic=clock.monotonic, sleep=clock.sleep, wall_clock=clock.wall,
            ).run()
        self.assertEqual(result["tick_count"], 179)
        self.assertTrue(session.settled)
        self.assertEqual(result["report_files"], {"report": "R2a.json"})

    def test_stops_when_provider_work_falls_more_than_40_seconds_behind(self):
        clock = FakeTime()
        session = FakeSession()
        driver = FakeDriver(session, clock)
        driver.processing_delay = 61.0
        with self.assertRaisesRegex(RuntimeError, "fell more than 40 seconds behind schedule"):
            Arena50LiveRoundOrchestrator(driver, session, "/tmp/arena50-test",
                monotonic=clock.monotonic, sleep=clock.sleep, wall_clock=clock.wall).run()
        self.assertEqual(session.tick_count, 1)
        self.assertFalse(session.settled)

    def test_rejects_final_quote_observed_before_round_end(self):
        clock = FakeTime()
        session = FakeSession()
        driver = FakeDriver(session, clock)
        driver.final_quote_age_seconds = 2.0
        with self.assertRaisesRegex(RuntimeError, "predates the scheduled round end"):
            Arena50LiveRoundOrchestrator(driver, session, "/tmp/arena50-test",
                monotonic=clock.monotonic, sleep=clock.sleep, wall_clock=clock.wall).run()
        self.assertFalse(session.settled)

    def test_refuses_to_start_after_round_window(self):
        clock = FakeTime()
        clock.epoch = START + 3601
        session = FakeSession()
        driver = FakeDriver(session, clock)
        with self.assertRaisesRegex(RuntimeError, "elapsed"):
            Arena50LiveRoundOrchestrator(
                driver, session, "/tmp/arena50-test",
                monotonic=clock.monotonic, sleep=clock.sleep, wall_clock=clock.wall,
            ).run()


if __name__ == "__main__":
    unittest.main()

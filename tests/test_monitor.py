import random
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1] / "app"))
from monitor import ProbeResult, SpeedtestMonitor


def config(**overrides):
    value = {"listen_address": "127.0.0.1", "listen_port": 9798, "monitoring": {"probes": {"targets": ["a", "b"], "degraded_after": 3}, "speedtest": {"scheduled": {"enabled": True, "interval_seconds": 21600, "jitter_seconds": 1800}, "diagnostic": {"enabled": True, "cooldown_seconds": 3600}}}}
    value.update(overrides)
    return value


class MonitorTest(unittest.TestCase):
    def monitor(self): return SpeedtestMonitor(config(), random.Random(1))

    def test_healthy_probe_does_not_trigger_speedtest(self):
        monitor = self.monitor(); monitor._run_speedtest = lambda reason: self.fail(reason)
        monitor._handle_probe(ProbeResult("a", True, .01, 0, .001), 4000)

    def test_one_failed_probe_does_not_trigger_speedtest(self):
        monitor = self.monitor(); monitor._run_speedtest = lambda reason: self.fail(reason)
        monitor._handle_probe(ProbeResult("a", False, None, 1, None), 4000)

    def test_persistent_degradation_triggers_one_diagnostic(self):
        monitor, calls = self.monitor(), []
        monitor._run_speedtest = calls.append
        for now in (4000, 4001, 4002): monitor._handle_probe(ProbeResult("a", False, None, 1, None), now)
        self.assertEqual(calls, ["diagnostic"])

    def test_diagnostic_cooldown_prevents_repeated_tests(self):
        monitor, calls = self.monitor(), []
        monitor._run_speedtest = calls.append
        for now in range(4000, 4005): monitor._handle_probe(ProbeResult("a", False, None, 1, None), now)
        self.assertEqual(calls, ["diagnostic"])

    def test_target_rotation_and_jitter_are_valid(self):
        monitor = self.monitor(); self.assertEqual([monitor._next_target() for _ in range(4)], ["a", "b", "a", "b"])
        self.assertTrue(all(1 <= monitor._jittered_delay(10, 100) <= 110 for _ in range(20)))

    def test_disabled_scheduled_speedtest_is_retained_in_configuration(self):
        value = config(); value["monitoring"]["speedtest"]["scheduled"]["enabled"] = False
        self.assertFalse(SpeedtestMonitor(value).scheduled_enabled)


if __name__ == "__main__": unittest.main()

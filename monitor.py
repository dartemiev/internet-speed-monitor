import json
import logging
import os
import random
import re
import subprocess
import time
from dataclasses import dataclass
from typing import Any

import yaml
from prometheus_client import Counter, Gauge, generate_latest, start_http_server

from telemetry_publish import MetricPusher

logging.basicConfig(level=getattr(logging, os.environ.get("LOG_LEVEL", "INFO").upper(), logging.INFO), format="%(asctime)s %(levelname)s %(message)s")
LOGGER = logging.getLogger("internet-speed-monitor")
PROBE_SUCCESS = Gauge("internet_probe_success", "1 when the latest lightweight probe reached its target.", ["target"])
PROBE_LATENCY = Gauge("internet_probe_latency_seconds", "Mean lightweight probe latency.", ["target"])
PROBE_LOSS = Gauge("internet_probe_packet_loss_ratio", "Lightweight probe packet-loss ratio.", ["target"])
PROBE_JITTER = Gauge("internet_probe_jitter_seconds", "Lightweight probe latency standard deviation.", ["target"])
DEGRADED = Gauge("internet_connection_degraded", "1 when consecutive probes indicate degraded connectivity.")
SPEEDTEST_LAST = Gauge("internet_speedtest_last_timestamp", "Unix timestamp of latest throughput-test attempt.", ["reason"])
SPEEDTEST_TRIGGER = Counter("internet_speedtest_trigger", "Throughput-test attempts.", ["reason"])
SPEEDTEST_SKIPPED = Counter("internet_speedtest_skipped", "Skipped automatic throughput tests.", ["reason"])
SCHEDULE_INTERVAL = Gauge("internet_speedtest_schedule_interval_seconds", "Configured scheduled throughput-test interval.", ["job_name"])
DOWNLOAD_BPS = Gauge("internet_speedtest_download_bits_per_second", "Measured download throughput.", ["job_name", "server_id", "server_name", "region"])
UPLOAD_BPS = Gauge("internet_speedtest_upload_bits_per_second", "Measured upload throughput.", ["job_name", "server_id", "server_name", "region"])
PING_MS = Gauge("internet_speedtest_ping_ms", "Measured speedtest ping latency.", ["job_name", "server_id", "server_name", "region"])
SUCCESS = Gauge("internet_speedtest_success", "1 when latest speedtest succeeded.", ["job_name", "server_id", "server_name", "region"])
REGION_DOWNLOAD_BPS = Gauge("internet_speedtest_region_download_bits_per_second", "Measured download throughput by region.", ["job_name", "region"])
REGION_UPLOAD_BPS = Gauge("internet_speedtest_region_upload_bits_per_second", "Measured upload throughput by region.", ["job_name", "region"])
REGION_PING_MS = Gauge("internet_speedtest_region_ping_ms", "Measured speedtest latency by region.", ["job_name", "region"])
REGION_SUCCESS = Gauge("internet_speedtest_region_success", "1 when latest speedtest succeeded by region.", ["job_name", "region"])
IN_PROGRESS = Gauge("internet_speedtest_in_progress", "1 while a throughput test is running.", ["job_name", "region"])
OOKLA_ACCEPT_ARGS = ["--accept-license", "--accept-gdpr"]

@dataclass(frozen=True)
class ProbeResult:
    target: str
    success: bool
    latency_seconds: float | None
    loss_ratio: float
    jitter_seconds: float | None

class SpeedtestMonitor:
    def __init__(self, config: dict[str, Any], rng: random.Random | None = None) -> None:
        self.listen_address, self.listen_port = config["listen_address"], int(config["listen_port"])
        self.poll_interval_seconds = int(config.get("poll_interval_seconds", 5)); self.speedtest_binary = config.get("speedtest_binary", "speedtest")
        self.speedtest_timeout_seconds = int(config.get("speedtest_timeout_seconds", 180)); self.speedtest_extra_args = list(config.get("speedtest_extra_args", []))
        self.metric_pusher, self.rng = MetricPusher(), rng or random.Random()
        monitoring, probes = config.get("monitoring", {}), config.get("monitoring", {}).get("probes", {})
        self.probe_targets = [str(value) for value in probes.get("targets", ["1.1.1.1", "8.8.8.8", "9.9.9.9"])]
        if not self.probe_targets: raise ValueError("monitoring.probes.targets must not be empty")
        self.probe_interval_seconds, self.probe_jitter_seconds = int(probes.get("interval_seconds", 60)), int(probes.get("jitter_seconds", 15))
        self.degraded_after = int(probes.get("degraded_after", 3)); self.latency_threshold_seconds = float(probes.get("latency_threshold_ms", 150)) / 1000
        self.loss_threshold = float(probes.get("packet_loss_threshold_percent", 20)) / 100; self.probe_count, self.probe_timeout_seconds = int(probes.get("count", 3)), int(probes.get("timeout_seconds", 2))
        speedtest, scheduled, diagnostic = monitoring.get("speedtest", {}), monitoring.get("speedtest", {}).get("scheduled", {}), monitoring.get("speedtest", {}).get("diagnostic", {})
        self.scheduled_enabled, self.scheduled_interval, self.scheduled_jitter = bool(scheduled.get("enabled", True)), int(scheduled.get("interval_seconds", 21600)), int(scheduled.get("jitter_seconds", 1800))
        self.diagnostic_enabled, self.diagnostic_cooldown = bool(diagnostic.get("enabled", True)), int(diagnostic.get("cooldown_seconds", 3600))
        if self.scheduled_interval <= 0 or self.probe_interval_seconds <= 0: raise ValueError("monitoring intervals must be positive")
        SCHEDULE_INTERVAL.labels(job_name="local-provider").set(self.scheduled_interval)
        self.next_probe, self.next_scheduled, self.target_index, self.consecutive_degraded, self.last_diagnostic = 0.0, 0.0, 0, 0, 0.0

    def _jittered_delay(self, interval: int, jitter: int) -> float:
        return max(1.0, interval + self.rng.uniform(-max(0, jitter), max(0, jitter)))

    def _next_target(self) -> str:
        result = self.probe_targets[self.target_index % len(self.probe_targets)]; self.target_index += 1; return result

    def run_forever(self) -> None:
        start_http_server(addr=self.listen_address, port=self.listen_port)
        self.next_probe = time.time(); self.next_scheduled = time.time() + self._jittered_delay(self.scheduled_interval, self.scheduled_jitter)
        while True:
            now, changed = time.time(), False
            if now >= self.next_probe:
                self._handle_probe(self._probe(self._next_target()), now); self.next_probe = time.time() + self._jittered_delay(self.probe_interval_seconds, self.probe_jitter_seconds); changed = True
            if self.scheduled_enabled and now >= self.next_scheduled:
                self._run_speedtest("scheduled"); self.next_scheduled = time.time() + self._jittered_delay(self.scheduled_interval, self.scheduled_jitter); changed = True
            if changed: self.metric_pusher.enqueue_and_flush(generate_latest())
            else: self.metric_pusher.flush_pending()
            time.sleep(self.poll_interval_seconds)

    def _probe(self, target: str) -> ProbeResult:
        try:
            completed = subprocess.run(["ping", "-n", "-c", str(self.probe_count), "-W", str(self.probe_timeout_seconds), target], capture_output=True, text=True, timeout=self.probe_count * (self.probe_timeout_seconds + 1), check=False)
            output = completed.stdout + completed.stderr; loss_match = re.search(r"(\d+(?:\.\d+)?)%\s*packet loss", output)
            samples = [float(value) / 1000 for value in re.findall(r"time[=<]([\d.]+)\s*ms", output)]; loss = float(loss_match.group(1)) / 100 if loss_match else (0 if completed.returncode == 0 else 1)
            mean = sum(samples) / len(samples) if samples else None; jitter = (sum((sample - mean) ** 2 for sample in samples) / len(samples)) ** .5 if mean is not None and len(samples) > 1 else None
            return ProbeResult(target, completed.returncode == 0 and bool(samples), mean, loss, jitter)
        except (OSError, subprocess.TimeoutExpired) as exc:
            LOGGER.warning("probe target=%s failed: %s", target, exc); return ProbeResult(target, False, None, 1, None)

    def _handle_probe(self, result: ProbeResult, now: float) -> None:
        PROBE_SUCCESS.labels(target=result.target).set(int(result.success)); PROBE_LOSS.labels(target=result.target).set(result.loss_ratio)
        if result.latency_seconds is not None: PROBE_LATENCY.labels(target=result.target).set(result.latency_seconds)
        if result.jitter_seconds is not None: PROBE_JITTER.labels(target=result.target).set(result.jitter_seconds)
        degraded = not result.success or result.loss_ratio >= self.loss_threshold or (result.latency_seconds is not None and result.latency_seconds >= self.latency_threshold_seconds)
        self.consecutive_degraded = self.consecutive_degraded + 1 if degraded else 0; persistent = self.consecutive_degraded >= self.degraded_after; DEGRADED.set(int(persistent))
        if persistent and self.diagnostic_enabled:
            if now - self.last_diagnostic >= self.diagnostic_cooldown: self._run_speedtest("diagnostic"); self.last_diagnostic = now
            else: SPEEDTEST_SKIPPED.labels(reason="cooldown").inc()

    def _run_speedtest(self, reason: str) -> None:
        labels = {"job_name":"local-provider", "server_id":"auto", "server_name":"Auto-selected local server", "region":"local"}
        IN_PROGRESS.labels(job_name="local-provider", region="local").set(1)
        try:
            completed = subprocess.run([self.speedtest_binary, "-f", "json", *OOKLA_ACCEPT_ARGS, *self.speedtest_extra_args], check=True, capture_output=True, text=True, timeout=self.speedtest_timeout_seconds)
            data = json.loads(completed.stdout); server = data.get("server", {}); labels["server_id"], labels["server_name"] = str(server.get("id", "auto")), str(server.get("name") or labels["server_name"])
            ping, download, upload = float(data["ping"]["latency"]), float(data["download"]["bandwidth"]) * 8, float(data["upload"]["bandwidth"]) * 8
            PING_MS.labels(**labels).set(ping); DOWNLOAD_BPS.labels(**labels).set(download); UPLOAD_BPS.labels(**labels).set(upload); SUCCESS.labels(**labels).set(1)
            region = {"job_name":"local-provider", "region":"local"}; REGION_PING_MS.labels(**region).set(ping); REGION_DOWNLOAD_BPS.labels(**region).set(download); REGION_UPLOAD_BPS.labels(**region).set(upload); REGION_SUCCESS.labels(**region).set(1)
        except Exception as exc:
            SUCCESS.labels(**labels).set(0); REGION_SUCCESS.labels(job_name="local-provider", region="local").set(0); LOGGER.error("speedtest failed reason=%s error=%s", reason, exc)
        finally: SPEEDTEST_LAST.labels(reason=reason).set(time.time()); SPEEDTEST_TRIGGER.labels(reason=reason).inc(); IN_PROGRESS.labels(job_name="local-provider", region="local").set(0)

def load_config(path: str) -> dict[str, Any]:
    with open(path, encoding="utf-8") as handle: config = yaml.safe_load(handle) or {}
    missing = [key for key in ("listen_address", "listen_port") if key not in config]
    if missing: raise ValueError(f"Missing required config keys: {', '.join(missing)}")
    return config

def main() -> None:
    config = load_config(os.environ.get("CONFIG_PATH", "/app/config/config.yml")); config.setdefault("speedtest_binary", os.environ.get("SPEEDTEST_BINARY", "speedtest")); SpeedtestMonitor(config).run_forever()

if __name__ == "__main__": main()

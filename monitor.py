import json
import logging
import os
import shlex
import subprocess
import time
from dataclasses import dataclass
from typing import Any

import yaml
from prometheus_client import Gauge, generate_latest, start_http_server

from telemetry_publish import MetricPusher

LOG_LEVEL = os.environ.get("LOG_LEVEL", "INFO").upper()
logging.basicConfig(
    level=getattr(logging, LOG_LEVEL, logging.INFO),
    format="%(asctime)s %(levelname)s %(message)s",
)
LOGGER = logging.getLogger("internet-speed-monitor")

PING_MS = Gauge(
    "internet_speedtest_ping_ms",
    "Measured ping latency in milliseconds.",
    ["job_name", "server_id", "server_name", "region"],
)
REGION_PING_MS = Gauge(
    "internet_speedtest_region_ping_ms",
    "Measured ping latency in milliseconds aggregated at region level.",
    ["job_name", "region"],
)
DOWNLOAD_BPS = Gauge(
    "internet_speedtest_download_bits_per_second",
    "Measured download throughput in bits per second.",
    ["job_name", "server_id", "server_name", "region"],
)
REGION_DOWNLOAD_BPS = Gauge(
    "internet_speedtest_region_download_bits_per_second",
    "Measured download throughput in bits per second aggregated at region level.",
    ["job_name", "region"],
)
UPLOAD_BPS = Gauge(
    "internet_speedtest_upload_bits_per_second",
    "Measured upload throughput in bits per second.",
    ["job_name", "server_id", "server_name", "region"],
)
REGION_UPLOAD_BPS = Gauge(
    "internet_speedtest_region_upload_bits_per_second",
    "Measured upload throughput in bits per second aggregated at region level.",
    ["job_name", "region"],
)
SUCCESS = Gauge(
    "internet_speedtest_success",
    "1 when the last speed test succeeded, 0 otherwise.",
    ["job_name", "server_id", "server_name", "region"],
)
REGION_SUCCESS = Gauge(
    "internet_speedtest_region_success",
    "1 when the last speed test succeeded, 0 otherwise, aggregated at region level.",
    ["job_name", "region"],
)
LAST_RUN = Gauge(
    "internet_speedtest_last_run_timestamp_seconds",
    "Unix timestamp of the last attempt.",
    ["job_name", "server_id", "server_name", "region"],
)
REGION_LAST_RUN = Gauge(
    "internet_speedtest_region_last_run_timestamp_seconds",
    "Unix timestamp of the last attempt aggregated at region level.",
    ["job_name", "region"],
)
DURATION = Gauge(
    "internet_speedtest_duration_seconds",
    "Duration of the last speed test attempt.",
    ["job_name", "server_id", "server_name", "region"],
)
REGION_DURATION = Gauge(
    "internet_speedtest_region_duration_seconds",
    "Duration of the last speed test attempt aggregated at region level.",
    ["job_name", "region"],
)
SCHEDULE_INTERVAL = Gauge(
    "internet_speedtest_schedule_interval_seconds",
    "Configured schedule interval per job.",
    ["job_name"],
)

OOKLA_ACCEPT_ARGS = ["--accept-license", "--accept-gdpr"]


@dataclass(frozen=True)
class Target:
    server_id: str
    server_name: str
    region: str


@dataclass
class Job:
    name: str
    interval_seconds: int
    targets: list[Target]
    next_run: float = 0.0


class SpeedtestMonitor:
    def __init__(self, config: dict[str, Any]) -> None:
        self.listen_address = config["listen_address"]
        self.listen_port = int(config["listen_port"])
        self.poll_interval_seconds = int(config.get("poll_interval_seconds", 5))
        self.speedtest_binary = config.get("speedtest_binary", "speedtest")
        self.speedtest_extra_args = list(config.get("speedtest_extra_args", []))
        self.speedtest_timeout_seconds = int(config.get("speedtest_timeout_seconds", 180))
        self.state_dir = config.get("state_dir", "/var/lib/internet-speed-monitor/state")
        self.server_cache_path = os.path.join(self.state_dir, "server-cache.json")
        self.metric_pusher = MetricPusher()
        self.server_cache = self._load_server_cache()
        self.jobs = self._load_jobs(config.get("jobs", []))
        if not self.jobs:
            raise ValueError("At least one job must be configured.")

    def _load_jobs(self, jobs_config: list[dict[str, Any]]) -> list[Job]:
        jobs: list[Job] = []
        for job_cfg in jobs_config:
            name = str(job_cfg["name"])
            interval_seconds = int(job_cfg["interval_seconds"])
            if interval_seconds <= 0:
                raise ValueError(f"Job {name} must have interval_seconds > 0")
            targets = [
                Target(
                    server_id=str(target.get("server_id", "auto")),
                    server_name=str(target.get("server_name") or target.get("server_id") or "auto"),
                    region=str(target["region"]),
                )
                for target in job_cfg.get("targets", [])
            ]
            if not targets:
                raise ValueError(f"Job {name} must define at least one target")
            jobs.append(Job(name=name, interval_seconds=interval_seconds, targets=targets, next_run=0.0))
            SCHEDULE_INTERVAL.labels(job_name=name).set(interval_seconds)
        return jobs

    def run_forever(self) -> None:
        start_http_server(addr=self.listen_address, port=self.listen_port)
        LOGGER.info(
            "metrics server listening on %s:%s for %d job(s)",
            self.listen_address,
            self.listen_port,
            len(self.jobs),
        )
        while True:
            now = time.time()
            ran_job = False
            for job in self.jobs:
                if now >= job.next_run:
                    self._run_job(job)
                    job.next_run = time.time() + job.interval_seconds
                    ran_job = True
            if ran_job:
                self.metric_pusher.enqueue_and_flush(generate_latest())
            else:
                self.metric_pusher.flush_pending()
            time.sleep(self.poll_interval_seconds)

    def _run_job(self, job: Job) -> None:
        LOGGER.info("running job=%s targets=%d", job.name, len(job.targets))
        for target in job.targets:
            self._run_target(job, target)

    def _run_target(self, job: Job, target: Target) -> None:
        labels = {
            "job_name": job.name,
            "server_id": target.server_id,
            "server_name": target.server_name,
            "region": target.region,
        }
        region_labels = {
            "job_name": job.name,
            "region": target.region,
        }
        start_time = time.time()
        LOGGER.info("speedtest start job=%s server_id=%s server_name=%s", job.name, target.server_id, target.server_name)
        try:
            completed = self._run_speedtest(target.server_id)
            result = json.loads(completed.stdout)
            self._record_success(job, target, labels, region_labels, result)
        except Exception as exc:
            if self._retry_with_cached_server(job, target, labels, region_labels, exc):
                return
            self._record_failure(job, target, labels, region_labels, exc)
        finally:
            finished = time.time()
            duration_seconds = finished - start_time
            LAST_RUN.labels(**labels).set(finished)
            DURATION.labels(**labels).set(duration_seconds)
            REGION_LAST_RUN.labels(**region_labels).set(finished)
            REGION_DURATION.labels(**region_labels).set(duration_seconds)

    def _build_speedtest_cmd(self, server_id: str | None) -> list[str]:
        cmd = [self.speedtest_binary, "-f", "json", *OOKLA_ACCEPT_ARGS]
        if server_id and server_id.lower() != "auto":
            cmd.extend(["-s", server_id])
        cmd.extend(self.speedtest_extra_args)
        return cmd

    def _run_speedtest(self, server_id: str) -> subprocess.CompletedProcess[str]:
        cmd = self._build_speedtest_cmd(server_id)
        try:
            return subprocess.run(
                cmd,
                check=True,
                capture_output=True,
                text=True,
                timeout=self.speedtest_timeout_seconds,
            )
        except subprocess.CalledProcessError as exc:
            if not self._should_retry_without_server(server_id, exc.stderr):
                raise
            LOGGER.warning(
                "speedtest server_id=%s is unavailable, retrying with auto-selected server",
                server_id,
            )
            fallback_cmd = self._build_speedtest_cmd("auto")
            return subprocess.run(
                fallback_cmd,
                check=True,
                capture_output=True,
                text=True,
                timeout=self.speedtest_timeout_seconds,
            )

    @staticmethod
    def _should_retry_without_server(server_id: str, stderr: str | None) -> bool:
        if not server_id or server_id.lower() == "auto" or not stderr:
            return False
        lowered = stderr.lower()
        return "noserversexception" in lowered or "name does not resolve" in lowered

    def _record_success(
        self,
        job: Job,
        target: Target,
        labels: dict[str, str],
        region_labels: dict[str, str],
        result: dict[str, Any],
    ) -> None:
        server = result.get("server", {})
        ping_ms = float(result["ping"]["latency"])
        download_bps = float(result["download"]["bandwidth"]) * 8.0
        upload_bps = float(result["upload"]["bandwidth"]) * 8.0
        effective_server_id = str(server.get("id", target.server_id))
        effective_server_name = str(server.get("name") or target.server_name)
        labels["server_id"] = effective_server_id
        labels["server_name"] = effective_server_name
        PING_MS.labels(**labels).set(ping_ms)
        DOWNLOAD_BPS.labels(**labels).set(download_bps)
        UPLOAD_BPS.labels(**labels).set(upload_bps)
        SUCCESS.labels(**labels).set(1)
        REGION_PING_MS.labels(**region_labels).set(ping_ms)
        REGION_DOWNLOAD_BPS.labels(**region_labels).set(download_bps)
        REGION_UPLOAD_BPS.labels(**region_labels).set(upload_bps)
        REGION_SUCCESS.labels(**region_labels).set(1)
        self._update_server_cache(job.name, target.region, effective_server_id, effective_server_name)
        LOGGER.info(
            "speedtest ok job=%s server_id=%s effective_server_id=%s ping_ms=%.2f download_bps=%.0f upload_bps=%.0f",
            job.name,
            target.server_id,
            effective_server_id,
            ping_ms,
            download_bps,
            upload_bps,
        )

    def _record_failure(
        self,
        job: Job,
        target: Target,
        labels: dict[str, str],
        region_labels: dict[str, str],
        exc: Exception,
    ) -> None:
        SUCCESS.labels(**labels).set(0)
        REGION_SUCCESS.labels(**region_labels).set(0)
        LOGGER.error(
            "speedtest failed job=%s server_id=%s cmd=%s error=%s",
            job.name,
            target.server_id,
            shlex.join(self._build_speedtest_cmd(target.server_id)),
            exc,
        )
        if isinstance(exc, subprocess.CalledProcessError) and exc.stderr:
            LOGGER.error("speedtest stderr server_id=%s: %s", target.server_id, exc.stderr.strip())

    def _retry_with_cached_server(
        self,
        job: Job,
        target: Target,
        labels: dict[str, str],
        region_labels: dict[str, str],
        exc: Exception,
    ) -> bool:
        if target.server_id.lower() != "auto":
            return False
        cached = self.server_cache.get(self._cache_key(job.name, target.region))
        if not cached:
            return False
        cached_server_id = str(cached.get("server_id") or "")
        cached_server_name = str(cached.get("server_name") or target.server_name)
        if not cached_server_id:
            return False
        LOGGER.warning(
            "speedtest auto failed job=%s region=%s, retrying cached server_id=%s server_name=%s",
            job.name,
            target.region,
            cached_server_id,
            cached_server_name,
        )
        try:
            completed = self._run_speedtest(cached_server_id)
            result = json.loads(completed.stdout)
            self._record_success(job, target, labels, region_labels, result)
            return True
        except Exception as retry_exc:
            LOGGER.error(
                "speedtest cached fallback failed job=%s region=%s server_id=%s error=%s",
                job.name,
                target.region,
                cached_server_id,
                retry_exc,
            )
            if isinstance(retry_exc, subprocess.CalledProcessError) and retry_exc.stderr:
                LOGGER.error("speedtest stderr cached server_id=%s: %s", cached_server_id, retry_exc.stderr.strip())
            return False

    def _load_server_cache(self) -> dict[str, dict[str, str]]:
        try:
            with open(self.server_cache_path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
            if isinstance(data, dict):
                return {str(key): value for key, value in data.items() if isinstance(value, dict)}
        except FileNotFoundError:
            return {}
        except Exception as exc:
            LOGGER.warning("failed to load server cache path=%s error=%s", self.server_cache_path, exc)
        return {}

    def _update_server_cache(self, job_name: str, region: str, server_id: str, server_name: str) -> None:
        os.makedirs(self.state_dir, exist_ok=True)
        key = self._cache_key(job_name, region)
        self.server_cache[key] = {"server_id": server_id, "server_name": server_name}
        tmp_path = f"{self.server_cache_path}.tmp"
        with open(tmp_path, "w", encoding="utf-8") as handle:
            json.dump(self.server_cache, handle, sort_keys=True)
        os.replace(tmp_path, self.server_cache_path)

    @staticmethod
    def _cache_key(job_name: str, region: str) -> str:
        return f"{job_name}:{region}"


def load_config(path: str) -> dict[str, Any]:
    with open(path, "r", encoding="utf-8") as handle:
        config = yaml.safe_load(handle) or {}
    required = ["listen_address", "listen_port", "jobs"]
    missing = [key for key in required if key not in config]
    if missing:
        raise ValueError(f"Missing required config keys: {', '.join(missing)}")
    return config


def run_server_list(speedtest_binary: str) -> None:
    cmd = [speedtest_binary, "-L", *OOKLA_ACCEPT_ARGS]
    completed = subprocess.run(cmd, check=True)
    raise SystemExit(completed.returncode)


def main() -> None:
    command = os.environ.get("MONITOR_COMMAND", "run")
    speedtest_binary = os.environ.get("SPEEDTEST_BINARY", "speedtest")
    if command == "list-servers":
        run_server_list(speedtest_binary)
    config_path = os.environ.get("CONFIG_PATH", "/app/config/config.yml")
    config = load_config(config_path)
    if "speedtest_binary" not in config:
        config["speedtest_binary"] = speedtest_binary
    monitor = SpeedtestMonitor(config)
    monitor.run_forever()


if __name__ == "__main__":
    main()

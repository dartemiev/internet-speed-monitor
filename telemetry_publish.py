import logging
import os
import time
import subprocess
from pathlib import Path

from prometheus_client import Counter, Gauge

LOGGER = logging.getLogger("internet-speed-monitor.telemetry")

PUSH_SUCCESS = Gauge(
    "internet_speedtest_push_success",
    "1 when the last metric push succeeded, 0 otherwise.",
)
PUSH_LAST_RUN = Gauge(
    "internet_speedtest_push_last_run_timestamp_seconds",
    "Unix timestamp of the last metric push attempt.",
)
PUSH_QUEUE_DEPTH = Gauge(
    "internet_speedtest_push_queue_depth",
    "Number of metric payloads waiting for delivery.",
)
PUSH_NEXT_RETRY = Gauge(
    "internet_speedtest_push_next_retry_timestamp_seconds",
    "Unix timestamp when the next push retry is allowed.",
)
PUSH_LAST_ERROR = Gauge(
    "internet_speedtest_push_last_error_timestamp_seconds",
    "Unix timestamp of the last failed metric push attempt.",
)
PUSH_FAILURES = Counter(
    "internet_speedtest_push_failures_total",
    "Total number of failed metric push attempts.",
)
STARTUP_TIMESTAMP = Gauge(
    "internet_speedtest_service_start_timestamp_seconds",
    "Unix timestamp when the monitor process started.",
)


class MetricPusher:
    def __init__(self) -> None:
        self.push_url = os.environ.get("TELEMETRY_PUSH_URL", "").strip()
        self.bearer_token = os.environ.get("TELEMETRY_BEARER_TOKEN", "").strip()
        self.timeout_seconds = int(os.environ.get("TELEMETRY_PUSH_TIMEOUT_SECONDS", "15"))
        self.retry_initial_seconds = int(os.environ.get("TELEMETRY_RETRY_INITIAL_SECONDS", "15"))
        self.retry_max_seconds = int(os.environ.get("TELEMETRY_RETRY_MAX_SECONDS", "900"))
        self.spool_dir = Path(os.environ.get("TELEMETRY_SPOOL_DIR", "/tmp/internet-speed-monitor-spool"))
        self.max_spool_files = int(os.environ.get("TELEMETRY_MAX_SPOOL_FILES", "64"))
        self.enabled = bool(self.push_url)
        STARTUP_TIMESTAMP.set(time.time())
        self.next_retry_at = 0.0
        self.current_backoff_seconds = self.retry_initial_seconds
        if self.enabled and not self.bearer_token:
            raise ValueError("TELEMETRY_BEARER_TOKEN is required when TELEMETRY_PUSH_URL is set")
        if self.enabled:
            self.spool_dir.mkdir(parents=True, exist_ok=True)

    def enqueue_and_flush(self, payload: bytes) -> None:
        if not self.enabled:
            return
        self._enqueue(payload)
        self._flush_if_due()

    def flush_pending(self) -> None:
        if not self.enabled:
            return
        self._flush_if_due()

    def _enqueue(self, payload: bytes) -> None:
        existing = self._spool_files()
        while len(existing) >= self.max_spool_files:
            dropped = existing.pop(0)
            dropped.unlink(missing_ok=True)
            LOGGER.warning("dropped oldest telemetry payload %s because spool is full", dropped.name)
        timestamp_ns = time.time_ns()
        path = self.spool_dir / f"{timestamp_ns}.prom"
        path.write_bytes(payload)
        PUSH_QUEUE_DEPTH.set(len(self._spool_files()))

    def _flush_if_due(self) -> None:
        now = time.time()
        if now < self.next_retry_at:
            PUSH_NEXT_RETRY.set(self.next_retry_at)
            PUSH_QUEUE_DEPTH.set(len(self._spool_files()))
            return
        self._flush()

    def _flush(self) -> None:
        files = self._spool_files()
        PUSH_QUEUE_DEPTH.set(len(files))
        if not files:
            PUSH_NEXT_RETRY.set(0)
            return
        for path in files:
            attempt_ts = time.time()
            PUSH_LAST_RUN.set(attempt_ts)
            payload = path.read_bytes()
            try:
                self._push_payload(payload)
                path.unlink(missing_ok=True)
                PUSH_SUCCESS.set(1)
                self.current_backoff_seconds = self.retry_initial_seconds
                self.next_retry_at = 0.0
                PUSH_NEXT_RETRY.set(0)
                LOGGER.info("metrics push ok url=%s payload=%s", self.push_url, path.name)
            except Exception as exc:
                PUSH_SUCCESS.set(0)
                PUSH_FAILURES.inc()
                PUSH_LAST_ERROR.set(time.time())
                self.next_retry_at = time.time() + self.current_backoff_seconds
                PUSH_NEXT_RETRY.set(self.next_retry_at)
                LOGGER.error(
                    "metrics push failed url=%s payload=%s error=%s next_retry_in=%ss",
                    self.push_url,
                    path.name,
                    exc,
                    self.current_backoff_seconds,
                )
                self.current_backoff_seconds = min(self.current_backoff_seconds * 2, self.retry_max_seconds)
                break
            finally:
                PUSH_QUEUE_DEPTH.set(len(self._spool_files()))

    def _push_payload(self, payload: bytes) -> None:
        cmd = [
            "curl",
            "-fsS",
            "--connect-timeout",
            str(self.timeout_seconds),
            "--max-time",
            str(self.timeout_seconds),
            "-H",
            "Content-Type: text/plain; version=0.0.4; charset=utf-8",
            "-H",
            f"Authorization: Bearer {self.bearer_token}",
            "-H",
            "User-Agent: internet-speed-monitor/1.0",
            "--data-binary",
            "@-",
            self.push_url,
        ]
        completed = subprocess.run(cmd, input=payload, capture_output=True)
        if completed.returncode != 0:
            stderr = completed.stderr.decode("utf-8", errors="replace").strip()
            raise RuntimeError(stderr or f"curl exited with status {completed.returncode}")

    def _spool_files(self) -> list[Path]:
        if not self.enabled:
            return []
        return sorted(self.spool_dir.glob("*.prom"))

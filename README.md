# Internet Speed Monitor

A small Raspberry Pi Zero 2 W monitor that runs Ookla Speedtest measurements and exposes the results as Prometheus metrics. It supports frequent local measurements, less frequent regional measurements, optional remote telemetry publishing, and the Grafana dashboard used by the project.

## Blog post

This project was built as part of a deeper experiment with monitoring and debugging my home Internet connection.

The full story, design decisions, hardware mistakes, Grafana setup, and the evolution from a temporary debugging script into a permanent device are described here:

**Blog post:** Coming soon

<!-- TODO: Replace "Coming soon" with the final blog post URL before/after publication. -->

## What it does

The monitor runs Ookla Speedtests from a Raspberry Pi and exports:

- latency reported by Ookla;
- download and upload throughput;
- test success/failure;
- execution duration and measurement timestamps;
- telemetry publishing health.

The example configuration tests `local`, `north-america`, `south-america`, and `asia`. Local tests run every hour; remote regional tests run every 12 hours; the scheduler polls every 5 seconds. These practical values were selected empirically to balance useful history against Speedtest traffic and Raspberry Pi load. They are configurable, not universal recommendations.

`Ping` means `Ookla Speedtest → ping.latency`. This is not a standalone ICMP collector. The project does not collect ICMP packet loss, gateway latency, DNS latency, HTTP latency, or jitter. Regional tests are outbound `Raspberry Pi → remote Ookla server`, not external probes from a remote region toward the home network.

## How it works

```text
Ookla Speedtest
      ↓
  monitor.py
      ↓
Prometheus /metrics ──→ Grafana dashboard JSON
      ↓
 optional local spool
      ↓
telemetry_publish.py
      ↓
optional Prometheus/VictoriaMetrics-compatible ingest endpoint
```

The monitor works locally without a remote telemetry endpoint. When configured, it stores Prometheus snapshots in a bounded local spool and retries failed pushes with exponential backoff.

## Hardware

- Raspberry Pi Zero 2 W.
- Current Gigabit Ethernet expansion board: [reference link](https://a.aliexpress.com/_EG2bKdo).
- Optional AZDelivery 1.3 inch OLED display with I2C interface: [reference link](https://amzn.eu/d/0ip5H5zf). The display and custom enclosure are still being finalized and are not included in this repository.

The Pi Zero 2 W has Wi-Fi but no native Ethernet. This project intentionally uses wired Ethernet so Wi-Fi conditions are not another measurement variable.

> [!WARNING]
> Check the Ethernet board specification. The first board used for this project was limited to 100 Mbps. It worked correctly, but the monitoring device itself could never measure more than 100 Mbps. If your connection is faster than 100 Mbps, use a Gigabit-capable adapter/board. The first board was unsuitable for this use case, not defective.

## Configuration

```bash
cp config.example.yml config.yml
```

Change the listener address/port, test intervals, timeout, regions, and fixed Ookla server IDs as needed. Local omits `server_id` and therefore uses automatic Ookla selection. Remote IDs are examples: Ookla servers may change or disappear. Discover current servers with:

```bash
MONITOR_COMMAND=list-servers SPEEDTEST_BINARY=speedtest CONFIG_PATH=config.yml python3 monitor.py
```

The monitor accepts configuration through `CONFIG_PATH`; if unset, the code default is `/app/config/config.yml`. The default binary is `speedtest`, overridable with `SPEEDTEST_BINARY` or the YAML `speedtest_binary` key.

Optional telemetry environment variables:

```text
TELEMETRY_PUSH_URL=https://metrics.example.com/api/v1/import/prometheus
TELEMETRY_BEARER_TOKEN=YOUR_BEARER_TOKEN
```

Optional tuning variables include `TELEMETRY_PUSH_TIMEOUT_SECONDS` (15), `TELEMETRY_RETRY_INITIAL_SECONDS` (15), `TELEMETRY_RETRY_MAX_SECONDS` (900), `TELEMETRY_SPOOL_DIR`, and `TELEMETRY_MAX_SPOOL_FILES` (64). Never commit real credentials.

## Running

Required: Python 3 and the Ookla Speedtest CLI.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp config.example.yml config.yml
CONFIG_PATH=config.yml python monitor.py
```

Verify the local exporter in another terminal:

```bash
curl http://127.0.0.1:9798/metrics
```

The current application does not implement a `--config` command-line argument; use `CONFIG_PATH` as shown above.

## Metrics

| Metric | Meaning |
|---|---|
| `internet_speedtest_ping_ms` | Ookla latency in milliseconds, with target labels. |
| `internet_speedtest_download_bits_per_second` | Download throughput in bit/s, with target labels. |
| `internet_speedtest_upload_bits_per_second` | Upload throughput in bit/s, with target labels. |
| `internet_speedtest_success` | Latest target success, `1` or `0`. |
| `internet_speedtest_last_run_timestamp_seconds` | Unix timestamp of the latest target attempt. |
| `internet_speedtest_duration_seconds` | Duration of the latest target attempt. |
| `internet_speedtest_region_ping_ms` | Regional-label version of Ookla latency. |
| `internet_speedtest_region_download_bits_per_second` | Regional-label download throughput. |
| `internet_speedtest_region_upload_bits_per_second` | Regional-label upload throughput. |
| `internet_speedtest_push_success` | Whether the latest telemetry push succeeded. |
| `internet_speedtest_push_queue_depth` | Number of queued Prometheus snapshots. |
| `internet_speedtest_push_failures_total` | Counter of failed push attempts. |

The code also exports regional success/timestamp/duration, schedule interval, retry timestamp, last push error timestamp, and service start timestamp metrics.

## Grafana

Import [internet-speed-monitor.json](internet-speed-monitor.json) into an existing Grafana installation with a Prometheus-compatible datasource. The dashboard contains Local Download, Local Upload, ping/download/upload history, regional sections, Latest Status, Last Measurements, Successful Targets, and Execution Duration.

This repository does not include Grafana, VictoriaMetrics, Nginx, Alertmanager, or deployment configuration.

## Notes and limitations

- The telemetry spool defaults to 64 files; during a long outage, the oldest snapshots are dropped when the queue is full.
- Fixed Ookla server IDs are not permanent. Replace them when server discovery shows they are unavailable.
- Central telemetry is optional; local `/metrics` remains available without it.
- The display and custom 3D-printed enclosure are being finalized and will be added later.

## License

MIT License. See [LICENSE](LICENSE) for details.

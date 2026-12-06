# Internet Speed Monitor

Passive-first Internet health monitoring for small Linux hosts. It exports Prometheus metrics on port `9798` and can push them to VictoriaMetrics.

## Background

This is the software behind a small physical Internet speed monitor (Raspberry Pi, Ethernet adapter, OLED display and a 3D-printed case). The story behind it is on the blog:

- [The 100 Mbps Mystery: Every Conclusion Was Wrong](https://blog.artemiev.org/the-100-mbps-mystery/) - why continuous measurements were needed in the first place.
- [I Just Wanted to Know Why My Internet Was Slow. I Ended Up Building a Device to Monitor It.](https://blog.artemiev.org/building-a-physical-internet-speed-monitor/) - the hardware, display and Grafana side of the build.

The 3D-printable case (STL files, print settings and screws) is on [Printables](https://www.printables.com/model/1944596-internet-speed-monitor-enclosure-raspberry-pi-zero).

## OLED display

The [`display/`](display/) folder holds the companion service that shows ping, download and upload on the device's 1.3-inch I²C OLED. See [display/README.md](display/README.md) for wiring and installation.

## Responsible bandwidth usage

Full throughput tests transfer significant data, so they are not the primary health signal. The monitor rotates small ICMP probes between independent public resolvers, records availability, latency, packet loss and jitter, and only runs an auto-selected local Ookla test periodically or after persistent degradation. Scheduled cross-ocean tests are intentionally not part of the default configuration. Run targeted regional tests manually while troubleshooting if needed.

## Default behaviour

- One lightweight probe every 60 seconds with up to 15 seconds of random jitter.
- Probe targets rotate; the default pool is Cloudflare, Google and Quad9 addresses.
- A local, auto-selected Ookla test every six hours with up to 30 minutes of jitter.
- Three consecutive degraded probes can trigger one diagnostic test; further automatic tests wait one hour.
- No regional/cross-ocean speedtest job is configured or run by default.

`config/config.example.yml` is the public default. `config/config.yml` is the deployment configuration and has been migrated to the same conservative policy. Existing throughput metric names remain available; the old `jobs` configuration is no longer scheduled and should be replaced with `monitoring.speedtest`.

## Configuration

```yaml
monitoring:
  probes:
    interval_seconds: 60
    jitter_seconds: 15
    targets: ["1.1.1.1", "8.8.8.8", "9.9.9.9"]
    degraded_after: 3
    latency_threshold_ms: 150
    packet_loss_threshold_percent: 20
  speedtest:
    scheduled:
      enabled: true
      interval_seconds: 21600
      jitter_seconds: 1800
    diagnostic:
      enabled: true
      cooldown_seconds: 3600
```

Set `scheduled.enabled: false` to suppress periodic throughput tests. Manual tests remain possible with the installed `speedtest` CLI; they are deliberately outside the automatic scheduler.

## Metrics

New primary health metrics are `internet_probe_success`, `internet_probe_latency_seconds`, `internet_probe_packet_loss_ratio`, `internet_probe_jitter_seconds`, and `internet_connection_degraded`. Speedtest activity adds `internet_speedtest_in_progress` (1 while a test runs), `internet_speedtest_last_timestamp`, `internet_speedtest_trigger_total{reason}`, and `internet_speedtest_skipped_total{reason="cooldown"}`. Existing download/upload/ping regional metric names remain for historical Grafana data.

SNMP WAN counters are intentionally follow-up work: they are useful utilization telemetry but do not measure available Internet capacity and are not coupled to health checks.

## Deploy

Copy the example configuration, set telemetry credentials in `.env`, then use `./scripts/deploy.sh` on the target Linux host. The service is continuously running; scheduling is managed in-process, not by cron or a systemd timer.

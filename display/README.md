# OLED display

Small companion service that shows the latest speed test on a 128×64 I²C OLED
attached to the same Raspberry Pi as the monitor:

```
PING          5 ms
DOWN   301.00 Mb/s
UP     151.00 Mb/s
```

While a speed test runs, the screen switches to a short `PING / DOWNLOAD /
UPLOAD` progress animation, driven by the `internet_speedtest_in_progress`
metric.

The build uses a 1.3-inch SH1106 module (address `0x3C`). SSD1306 modules work
too: with `DISPLAY_BACKEND=auto` the service tries SH1106 first, then SSD1306.

## How it works

The service polls the monitor's Prometheus endpoint once a second, reads the
`local-provider` / `local` ping, download and upload values, and draws them
with Pillow through [luma.oled](https://github.com/rm-hull/luma.oled). It does
not run tests itself.

## Wiring

| OLED | Raspberry Pi |
| --- | --- |
| VCC | 3.3 V (pin 1) |
| GND | GND (pin 6) |
| SCL | GPIO 3 / SCL (pin 5) |
| SDA | GPIO 2 / SDA (pin 3) |

Enable I²C with `sudo raspi-config` → Interface Options → I2C, then check that
the display answers:

```bash
sudo apt install -y i2c-tools && sudo i2cdetect -y 1
```

`3c` should appear in the table.

## Install

On the Pi, from a copy of this repository:

```bash
sudo ./display/scripts/provision-pi.sh
```

The script installs the Python dependencies into `/opt/net-probe-display/.venv`,
creates the `net-probe-display` system user, writes the settings to
`/etc/default/net-probe-display` (only if the file does not exist) and enables
the `net-probe-display` systemd service.

## Settings

Environment variables in `/etc/default/net-probe-display`:

| Variable | Default | Meaning |
| --- | --- | --- |
| `NET_PROBE_METRICS_URL` | `http://127.0.0.1:9798/metrics` | Monitor metrics endpoint |
| `DISPLAY_BACKEND` | `auto` | `auto`, `sh1106` or `ssd1306` |
| `DISPLAY_WIDTH` | `128` | Panel width in pixels |
| `DISPLAY_HEIGHT` | `64` | Panel height in pixels |
| `DISPLAY_ROTATION` | `0` | luma rotation: 0, 1, 2 or 3 (× 90°) |
| `DISPLAY_CONTRAST` | `255` | 0–255 |
| `POLL_SECONDS` | `1` | How often the metrics are read |

Restart after a change: `sudo systemctl restart net-probe-display`.

## Preview without hardware

```bash
pip install Pillow requests
python display/scripts/simulate-display.py /tmp/display.gif
```

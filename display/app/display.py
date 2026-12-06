#!/usr/bin/env python3
import os
import time
from dataclasses import dataclass
import requests
from PIL import Image, ImageDraw, ImageFont

try:
    from luma.core.interface.serial import i2c
    from luma.oled.device import sh1106, ssd1306
except Exception:  # pragma: no cover
    i2c = None
    sh1106 = None
    ssd1306 = None


@dataclass(frozen=True)
class Sample:
    ping_ms: float | None
    download_bps: float | None
    upload_bps: float | None
    scraped_at: float
    in_progress: bool = False


def load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf",
    ]
    for path in candidates:
        if os.path.exists(path):
            return ImageFont.truetype(path, size=size)
    return ImageFont.load_default()


def read_metrics(url: str) -> Sample:
    text = requests.get(url, timeout=5).text
    ping = download = upload = None
    in_progress = False
    for line in text.splitlines():
        if not line or line.startswith("#"):
            continue
        if 'job_name="local-provider"' not in line or 'region="local"' not in line:
            continue
        if line.startswith("internet_speedtest_region_ping_ms{"):
            ping = float(line.rsplit(" ", 1)[1])
        elif line.startswith("internet_speedtest_region_download_bits_per_second{"):
            download = float(line.rsplit(" ", 1)[1])
        elif line.startswith("internet_speedtest_region_upload_bits_per_second{"):
            upload = float(line.rsplit(" ", 1)[1])
        elif line.startswith("internet_speedtest_in_progress{"):
            in_progress = float(line.rsplit(" ", 1)[1]) > 0
    return Sample(ping_ms=ping, download_bps=download, upload_bps=upload, scraped_at=time.time(), in_progress=in_progress)


def bits_to_mbps(bits_per_second: float | None) -> float | None:
    if bits_per_second is None:
        return None
    return bits_per_second / 1_000_000


def fmt_mbps(bits_per_second: float | None) -> str:
    value = bits_to_mbps(bits_per_second)
    return "n/a" if value is None else f"{value:.2f}"


def is_compact_display(width: int, height: int) -> bool:
    return width <= 128 or height <= 64


def render_dashboard(sample: Sample, width: int, height: int) -> Image.Image:
    """Render ping, download and upload as three rows on one screen."""
    img = Image.new("1", (width, height), 0)
    draw = ImageDraw.Draw(img)
    compact = is_compact_display(width, height)
    label_font = load_font(9 if compact else 11, bold=True)
    value_font = load_font(11 if compact else 16, bold=True)

    rows = [
        ("PING", "n/a" if sample.ping_ms is None else f"{sample.ping_ms:.0f}", "ms"),
        ("DOWN", fmt_mbps(sample.download_bps), "Mb/s"),
        ("UP", fmt_mbps(sample.upload_bps), "Mb/s"),
    ]
    row_height = 19 if compact else 22
    for index, (label, value, unit) in enumerate(rows):
        y = 2 + index * row_height
        draw.text((5, y), label, font=label_font, fill=255)
        value_bbox = draw.textbbox((0, 0), value, font=value_font)
        unit_bbox = draw.textbbox((0, 0), unit, font=label_font)
        right = width - 5
        draw.text((right - (unit_bbox[2] - unit_bbox[0]), y + 1), unit, font=label_font, fill=255)
        draw.text((right - (unit_bbox[2] - unit_bbox[0]) - 4 - (value_bbox[2] - value_bbox[0]), y), value, font=value_font, fill=255)
    return img


def render_progress(width: int, height: int, phase: int) -> Image.Image:
    """Render the compact measurement progress screen."""
    img = Image.new("1", (width, height), 0)
    draw = ImageDraw.Draw(img)
    font = load_font(10 if is_compact_display(width, height) else 14, bold=True)
    phases = ("PING", "DOWNLOAD", "UPLOAD")
    active = max(0, min(phase, len(phases) - 1))
    name = phases[active]
    bbox = draw.textbbox((0, 0), name, font=font)
    name_width = bbox[2] - bbox[0]
    dots_width = 3 * 5 + 2 * 5
    total_width = name_width + 12 + dots_width
    left = (width - total_width) // 2
    y = (height - (bbox[3] - bbox[1])) // 2
    draw.text((left, y), name, font=font, fill=255)
    dots_left = left + name_width + 12
    for dot in range(3):
        dot_left = dots_left + dot * 10
        box = (dot_left, y + 3, dot_left + 5, y + 8)
        if dot <= active:
            draw.ellipse(box, fill=255)
        else:
            draw.ellipse(box, outline=255, width=1)
    return img


def make_device(width: int, height: int, rotation: int, backend: str, contrast: int):
    if i2c is None or sh1106 is None or ssd1306 is None:
        raise RuntimeError("luma.oled is not available")
    serial = i2c(port=1, address=0x3C)
    if backend == "ssd1306":
        candidates = [ssd1306]
    elif backend == "sh1106":
        candidates = [sh1106]
    else:
        candidates = [sh1106, ssd1306]
    last_error: Exception | None = None
    for ctor in candidates:
        try:
            device = ctor(serial, width=width, height=height, rotate=rotation)
            device.contrast(contrast)
            return device
        except Exception as exc:  # pragma: no cover
            last_error = exc
    raise RuntimeError(f"unable to initialize display backend: {last_error}")


def main() -> None:
    metrics_url = os.environ.get("NET_PROBE_METRICS_URL", "http://127.0.0.1:9798/metrics")
    width = int(os.environ.get("DISPLAY_WIDTH", "128"))
    height = int(os.environ.get("DISPLAY_HEIGHT", "64"))
    rotation = int(os.environ.get("DISPLAY_ROTATION", "0"))
    backend = os.environ.get("DISPLAY_BACKEND", "auto").lower()
    contrast = int(os.environ.get("DISPLAY_CONTRAST", "255"))
    poll_seconds = int(os.environ.get("POLL_SECONDS", "1"))
    device = make_device(width, height, rotation, backend, contrast)
    sample = Sample(None, None, None, time.time())
    frame_index = 0

    while True:
        now = time.time()
        if now - sample.scraped_at >= poll_seconds or sample.ping_ms is None:
            try:
                sample = read_metrics(metrics_url)
            except Exception:
                sample = Sample(sample.ping_ms, sample.download_bps, sample.upload_bps, time.time(), sample.in_progress)

        if sample.in_progress:
            device.display(render_progress(width, height, frame_index // 5 % 3))
        else:
            device.display(render_dashboard(sample, width, height))
        frame_index += 1
        time.sleep(0.2)


if __name__ == "__main__":
    main()

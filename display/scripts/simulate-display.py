#!/usr/bin/env python3
"""Render a short dashboard simulation without touching the physical OLED."""

import sys
from pathlib import Path

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from display import Sample, render_dashboard, render_progress  # noqa: E402


frames = [
    Sample(None, None, None, 0),
    Sample(4, 312_000_000, 154_000_000, 1),
    Sample(3, 318_000_000, 159_000_000, 2),
    Sample(5, 301_000_000, 151_000_000, 3),
]

images = [render_progress(128, 64, index) for index in range(3)]
images.append(render_dashboard(frames[-1], 128, 64))
output = Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/net-probe-display-simulation.gif")
images[0].save(output, save_all=True, append_images=images[1:], duration=900, loop=0)
print(output)

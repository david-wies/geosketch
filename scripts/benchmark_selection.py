# Copyright 2026 David Wies
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Measure how long the canvas takes to show a selection change.

Opens a real window with N objects (one Circle and one Line for every two Points)
and selects them in random order. Two times are printed for each N, as median
and 95th percentile: ``blit`` is ``CanvasView.blit_selection`` alone, and ``screen``
adds Tk's own update and a round trip to the display server, after which the new
picture is on the screen. The target for ``screen`` is below 10 ms.

Run it from the repository root, with a display or under ``xvfb-run -a``::

    .venv/bin/python -m scripts.benchmark_selection [N ...]
"""

import argparse
import random
import time
import tkinter as tk
from typing import Any

import numpy as np

from geometry.canvas.canvas_view import CanvasView
from geometry.models import Circle, DirectionMode, DirectionUnits, GeoObject, Line, Point
from geometry.project import Project
from geometry.utils.events import EventBus

TARGET_MS = 10.0
DEFAULT_COUNTS = (50, 500, 5000)
WARM_UP = 10


def build_objects(count: int, rng: random.Random) -> list[GeoObject]:
    """Return ``count`` objects within one square kilometre at UTM coordinates."""
    look: dict[str, Any] = {"name": "", "alpha": 1.0, "visibility": True}
    paint: dict[str, Any] = look | {"line_color": "#0000ff", "fill_color": "#99b3ff"}
    objects: list[GeoObject] = []
    while len(objects) < count:
        number = len(objects)
        first, second = (
            Point(
                id=f"pt_{number + offset:05d}",
                easting=448000.0 + rng.uniform(0.0, 1000.0),
                northing=4649000.0 + rng.uniform(0.0, 1000.0),
                color="#ff0000",
                **look,
            )
            for offset in (0, 1)
        )
        circle = Circle(
            id=f"ci_{number:05d}",
            center_id=first.id,
            radius=rng.uniform(5.0, 50.0),
            **paint,
        )
        line = Line(
            id=f"ln_{number:05d}",
            point_a_id=first.id,
            point_b_id=second.id,
            direction=0.0,
            elevation=0.0,
            direction_mode=DirectionMode.AZIMUTH,
            direction_units=DirectionUnits.RADIANS,
            **paint,
        )
        objects += [first, second, circle, line]
    return objects[:count]


def measure(count: int, repeats: int, geometry: str) -> tuple[list[float], list[float]]:
    """Return the ``blit`` and ``screen`` times in milliseconds for ``count`` objects."""
    rng = random.Random(count)
    project = Project(EventBus())
    project.objects.update({obj.id: obj for obj in build_objects(count, rng)})
    root = tk.Tk()
    root.geometry(geometry)
    root.update()
    view = CanvasView(root, project)
    root.update()
    # Finishes the redraw that waits for the window size to settle.
    view.full_redraw()
    root.update()
    size = " x ".join(map(str, view.canvas.get_width_height(physical=True)))
    print(f"{count:>6} objects, canvas {size} px")

    ids = list(project.objects)
    blit_times: list[float] = []
    screen_times: list[float] = []
    for obj_id in rng.choices(ids, k=WARM_UP + repeats):
        start = time.perf_counter()
        view.blit_selection(obj_id)
        blitted = time.perf_counter()
        root.update_idletasks()
        root.winfo_pointerxy()
        shown = time.perf_counter()
        blit_times.append(1000.0 * (blitted - start))
        screen_times.append(1000.0 * (shown - start))
    view.teardown()
    root.destroy()
    return blit_times[WARM_UP:], screen_times[WARM_UP:]


def main() -> None:
    """Run the benchmark for the object counts on the command line."""
    parser = argparse.ArgumentParser(description="Measure the selection highlight latency.")
    parser.add_argument("counts", type=int, nargs="*", default=DEFAULT_COUNTS, metavar="N")
    parser.add_argument("--repeats", type=int, default=300)
    parser.add_argument("--geometry", default="1200x900", help="window size (default: 1200x900)")
    options = parser.parse_args()
    for count in options.counts:
        for name, times in zip(
            ("blit", "screen"), measure(count, options.repeats, options.geometry), strict=True
        ):
            median, p95 = np.percentile(times, [50, 95])
            verdict = "ok" if p95 < TARGET_MS else "TOO SLOW"
            print(f"    {name:<7} median {median:6.2f} ms   p95 {p95:6.2f} ms   {verdict}")


if __name__ == "__main__":
    main()

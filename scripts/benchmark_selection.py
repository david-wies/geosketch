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
and selects them in random order. Two times are measured for each N: ``blit`` is
``CanvasView.blit_selection`` alone, and ``screen`` adds Tk's own update and a round
trip to the display server, after which the new picture is on the screen. The mean,
standard deviation, median, 95th percentile, worst and longest time are printed, in
milliseconds. The target is a 95th percentile of ``screen`` below 10 ms.

``worst`` is the typical worst of about 100 changes: the changes are split into
groups of that size, and the median of the groups' worst times is printed. A rare
interruption by another program therefore does not count. It does count for ``max``,
the longest time of all.

Both are given for all selection changes and for two parts of them. A Line crosses
the whole canvas, and removing its highlight takes as long as drawing it, so
``line`` holds the changes from or to a Line and ``no line`` those between Points
and Circles.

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
GROUP_SIZE = 100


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


def measure(count: int, repeats: int, geometry: str) -> tuple[np.ndarray, np.ndarray]:
    """Time ``repeats`` selection changes among ``count`` objects.

    Returns the ``(blit, screen)`` times in milliseconds, one row per change, and
    whether each change is from or to a Line.
    """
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

    times: list[tuple[float, float]] = []
    selected = rng.choices(list(project.objects), k=WARM_UP + repeats)
    for obj_id in selected:
        start = time.perf_counter()
        view.blit_selection(obj_id)
        blitted = time.perf_counter()
        root.update_idletasks()
        root.winfo_pointerxy()
        shown = time.perf_counter()
        times.append((1000.0 * (blitted - start), 1000.0 * (shown - start)))
    view.teardown()
    root.destroy()
    is_line = np.array([isinstance(project.objects[obj_id], Line) for obj_id in selected])
    return np.array(times)[WARM_UP:], (is_line[1:] | is_line[:-1])[WARM_UP - 1 :]


def typical_worst(times: np.ndarray) -> float:
    """Return the median of the worst times of groups of about ``GROUP_SIZE``."""
    groups = np.array_split(times, max(len(times) // GROUP_SIZE, 1))
    return float(np.median([group.max() for group in groups]))


def report(label: str, times: np.ndarray) -> None:
    """Print statistics of the ``(blit, screen)`` rows, in milliseconds."""
    if len(times) == 0:
        return
    print(f"    {label} ({len(times)} changes)")
    for name, column in zip(("blit", "screen"), times.T, strict=True):
        median, p95 = np.percentile(column, [50, 95])
        verdict = "ok" if p95 < TARGET_MS else "TOO SLOW"
        print(
            f"      {name:<7} mean {column.mean():6.2f}   std {column.std():5.2f}   "
            f"median {median:6.2f}   p95 {p95:6.2f}   "
            f"worst {typical_worst(column):6.2f}   max {column.max():6.2f}   {verdict}"
        )


def main() -> None:
    """Run the benchmark for the object counts on the command line."""
    parser = argparse.ArgumentParser(description="Measure the selection highlight latency.")
    parser.add_argument("counts", type=int, nargs="*", default=DEFAULT_COUNTS, metavar="N")
    parser.add_argument("--repeats", type=int, default=300)
    parser.add_argument("--geometry", default="1200x900", help="window size (default: 1200x900)")
    options = parser.parse_args()
    for count in options.counts:
        times, with_line = measure(count, options.repeats, options.geometry)
        report("all", times)
        report("line", times[with_line])
        report("no line", times[~with_line])


if __name__ == "__main__":
    main()
